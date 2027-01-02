"""The driver of the Open Web API in Home Assistant (Plan 3.3, 3.12; package
OA-4a): the factory of an access and its connection.

``OpenWebApiDriverFactory`` builds one ``OpenWebApiConnection`` per access of
the kind (``access_behaviors.DRIVER_FACTORIES``). The connection loads the
pinned catalogs in the import executor, builds the client (the key only as a
``SecretValue``) and the provider of the access (open_web_api/provider.py),
and wires both to the one request gate of all Open Web API accesses of this
Home Assistant: the gate hears every answer (header listener) and the
transport refuses a request without its ticket (request guard). It never
waits for the network: the list of gateways is asked by the sources, in the
background.

The connection reports what the provider decides: the binding state of each
gateway to the runtime (``note_binding_state``), what the key may do
(``permission``) and the level of the budget (``quota_level``) for the
status and the diagnostics. A held 401 is confirmed by a timer once it is
due; after a confirmed 401 every request raises ``ApiKeyRejected`` without
sending, the list of gateways included, so the neutral cloud source ends
with ``AUTH_REQUIRED`` (from the list, or from its coordinator through
``SourceUpdates``) and the runtime starts Home Assistant's reauthentication
of this access (``ManagedEntry.schedule_reauthentication``).

The gate is bound to the store of the request gate (OA-2b): budgets,
pauses and cooldowns per gateway, the access pause with one row per access
in cloud_pauses, and the permission of each access per key epoch. The scope
of the platform endpoints of an access is ``<entry_id>:<connection_id>``.

Not wired yet: no registry row offers the kind (dark until OA-ON); a binding
does not start until its source and coordinator follow (OA-5a).
"""

from __future__ import annotations

import asyncio
import logging
import math
import time
from collections import Counter
from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from dataclasses import replace
from datetime import date, datetime, timedelta
from types import MappingProxyType
from typing import TYPE_CHECKING, Any, Final, TypeGuard, cast

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.update_coordinator import UpdateFailed
from homeassistant.loader import async_get_integration
from homeassistant.util import dt as dt_util
from homeassistant.util.hass_dict import HassKey

from . import coordinator as _plant_clock
from .access_types import ACCESS_TYPES, access_type
from .capabilities import ViewCapabilities
from .circuit_supply import canonical_supply_path
from .cloud_http import SecretValue
from .cloud_pauses import cloud_pause_store
from .cloud_results import _pointt_result
from .cloud_signals import SIGNALS_PATH
from .configuration import (
    STORAGE_VERSION,
    ConfigurationError,
    StoredBinding,
    StoredConnection,
    load_configuration,
)
from .configuration_management import section
from .connection_runtime import ConnectionPhase, SourceDriver, SourceFailure
from .const import DOMAIN, PollingProfile, polling_profile_from_options
from .coordinator import (
    _CLOUD_COPY_IN_USE,
    POLL_DUE_TOLERANCE_SECONDS,
    Freshness,
    IdleAfterFailure,
    SnapshotSource,
)
from .derived_sensors import made_from
from .discovery_inventory import ORIGIN_OPEN_WEB_API, DiscoveryInventory
from .discovery_partial import names_waiting, waits_for_names
from .entity_keys import LEGACY_KEYS, semantic_key
from .local_selection import LocalSelection, eligible_path
from .managed_cloud_source import ManagedCloudSource
from .managed_pointt import ManagedPointTCoordinator
from .null_reading import holds_value
from .open_web_api._spec_catalog import (
    K30_WEB,
    K40_WEB,
    WebCatalog,
    async_load_web_catalog,
)
from .open_web_api.client import (
    MAX_QUERY_PATHS,
    GatewayKind,
    OpenWebApiClient,
    gateway_kind,
    in_bulk_query,
    user_agent,
)
from .open_web_api.discovery import (
    ASSUMED_SHAPE,
    DiscoveryResult,
    GateStoreProgress,
    OpenWebApiDiscovery,
    PlantShape,
    judged_refusals,
    needs_rebuild,
)
from .open_web_api.phases import Phase
from .open_web_api.policy import FALLBACK_QUOTA, open_web_api_policy
from .open_web_api.provider import SNAPSHOT_VERSION as PROVIDER_SNAPSHOT_VERSION
from .open_web_api.provider import OpenWebApiProvider, OpenWebApiResourceClient
from .pointt import Gateway
from .pointt.exceptions import (
    AuthenticationError,
    PointTError,
    RequestDeferred,
    SourceStopped,
)
from .pointt.models import BatchItemResult, Resource
from .poll_group import PollGroup
from .read_plan import (
    PairedReads,
    ReadPlan,
    apply_read_plan,
    open_web_api_read_plan,
)
from .recordings.series import ALL_SERIES
from .request_gate import (
    LEVELS,
    Level,
    Purpose,
    QuotaPolicy,
    RequestGate,
    request_purpose,
)
from .request_gate_store import GateBinding, gate_store
from .resource_catalog import is_opt_in_diagnostic_resource, poll_group
from .resource_privacy import is_private_path
from .startup_data import StartupSession
from .write_policies import OPEN_WEB_API_WRITE_PLAN
from .write_service import (
    ClientWay,
    WayWriteService,
    WriteBlocked,
    open_web_api_view,
    read_guards,
    writable_by,
    write_locked,
    write_ways,
)

if TYPE_CHECKING:
    from .connection_runtime import ConnectionRuntime
    from .coordinator import ResourceSnapshot

_LOGGER = logging.getLogger(__name__)

# The one request gate of every Open Web API access of this Home Assistant
# and its binding to the store of the request gate (OA-2b).
GATE: Final[HassKey[RequestGate]] = HassKey(f"{DOMAIN}.open_web_api_gate")
GATE_BINDING: Final[HassKey[GateBinding]] = HassKey(
    f"{DOMAIN}.open_web_api_gate_binding"
)
_GATE_LOCK: Final[HassKey[asyncio.Lock]] = HassKey(f"{DOMAIN}.open_web_api_gate_lock")
# The name of this module's factory in access_behaviors.DRIVER_FACTORIES.
WEB_API_FACTORY: Final = "web_api"
# The kind of an Open Web API access: the row of the registry whose driver
# factory is this module's (R-1: the registry alone writes the kind out).
OPEN_WEB_API_KIND: Final = next(
    kind
    for kind, access in ACCESS_TYPES.items()
    if access.driver_factory == WEB_API_FACTORY
)
# The name of the gate in the store of the request gate.
GATE_NAME: Final = OPEN_WEB_API_KIND
# INV-34: the unoffered descriptions are held once a day.
HOLD_SECONDS: Final = 86400.0
# RV-OA-5a W5: the reasons for a new read plan (the source starts anew) and
# how long q of the gateway differs from the plan's before it counts.
REBUILD_DISCOVERY: Final = "discovery"
REBUILD_QUOTA: Final = "quota"
REBUILD_LOCAL_READINGS: Final = "local_readings"
QUOTA_REBUILD_SECONDS: Final = 86400.0
# B2 (OA-5a-N4): the paired readings the local access gives by its
# inventory differ from the plan's this long before the plan is computed
# anew (a local outage or a short change starts nothing; as q, 24 h).
LOCAL_REBUILD_SECONDS: Final = QUOTA_REBUILD_SECONDS
# RV-OA-5a-N4 K-6: the paired readings must equal those of the plan this long
# before a running difference ends (asymmetric: a reading that is in time
# again only for a moment does not start the 24 h anew).
LOCAL_EQUAL_SECONDS: Final = 3600.0
# RV-OA-5a-N4 W-1: after a start of the access the plan of an OL binding is
# built before the local source has published and measured its inventory;
# it is computed anew once, this many main intervals of the plan after the
# inventory came, at the next deadline of the main readings before the cycle
# reads them, when the paired readings it gives differ (its first look; no
# change in the sense of LOCAL_REBUILD_SECONDS; K-1: the start reads of the
# new source take the place of that cycle).
LOCAL_FIRST_INTERVALS: Final = 1


# A held 401 whose confirmation could not be sent is tried again after this.
CONFIRM_RETRY_SECONDS: Final = 60.0
# Plan 3.10: how long readings the read-back of a change took along answer
# the cycle after it (it starts once the change released the lock).
ALONG_VALID_SECONDS: Final = 15.0
# The answers to the probe while unavailable that show the gateway answering
# although the path refused (a refusal before sending has the status 0).
PROBE_ANSWERED: Final = frozenset({403, 404, 406})
# OA-ON-2-S03: per gateway the paths of the app's descriptions the Open Web
# API refused (PROBE_ANSWERED) before any reading of its own, over new starts
# of the source; a discovery that finds one takes it back.
REFUSED: Final[HassKey[dict[str, set[str]]]] = HassKey(f"{DOMAIN}.open_web_api_refused")
# 0f Nr. 31: per gateway the paths in doubt (refused without any answer, or in
# a wave), with the time the doubt began, over the sources of a binding until
# their own reading decides.
DOUBTFUL: Final[HassKey[dict[str, dict[str, datetime]]]] = HassKey(
    f"{DOMAIN}.open_web_api_doubtful"
)
_REFUSALS: Final = frozenset(f"http_{status}" for status in PROBE_ANSWERED)
# The same answers as results of a reading (cloud_results._result_category).
_REFUSED_RESULTS: Final = frozenset({"forbidden", "not_found"})
# RV-OA-LL round 12 (0f Nr. 33): a refused path is asked again once this
# long after its last refusal.
REFUSAL_RETRY: Final = timedelta(hours=24)
# INV-36: the purpose of the search for a setpoint after a change of the mode
# (P93): a reading of the settings (0f Nr. 42, P7: at most hourly in critical),
# so the spacing of probe_recovery stays for the probes after an outage.
SETPOINT_SEARCH: Final = Purpose.POLL_SETTINGS
# RV-OA-LL round 13: snapshots that are no answer of the Open Web API in a
# cycle: a stored description standing for a find (the discovery reports its
# real finds, _discovery_answered) and a reading of the local access.
_NO_CLOUD_ANSWER: Final = frozenset({SnapshotSource.DISCOVERY, SnapshotSource.LOCAL})


def source_offered() -> bool:
    """Whether a binding of the kind starts its source: dark until the
    registry row offers the kind (OA-ON; read through access_type, so the
    row alone switches it, RV-ON-3 K4)."""
    access = access_type(OPEN_WEB_API_KIND)
    return access is not None and access.offered


def access_scope(entry_id: str, connection_id: str) -> str:
    """The scope of the platform endpoints of an access in the gate: the key
    of the access as the store of the request gate writes it
    (``<entry_id>:<connection_id>``); a gateway ID never holds a colon."""
    return f"{entry_id}:{connection_id}"


async def async_access_removed(
    hass: HomeAssistant, entry_id: str, connection_id: str, kind: str
) -> None:
    """An access was removed from its entry: for an Open Web API access its
    section in the store of the request gate, its place in the gate binding
    and its row of the access pause go (OA-M-18); other kinds keep nothing
    there."""
    if kind != OPEN_WEB_API_KIND:
        return
    # cloud_pauses before the store (its rows of the access pause).
    await cloud_pause_store(hass).async_initialize()
    await gate_store(hass).async_remove_access(entry_id, connection_id)


async def async_open_web_api_gate(hass: HomeAssistant) -> RequestGate:
    """The request gate of every Open Web API access (Plan 3.7: one pause of
    the access holds every access), with the positive list and the PUT list
    of both pinned variants (each request is checked against its gateway's
    own type by the provider). It is built once per run of Home Assistant
    with what the store kept for the gateways and accesses of the stored
    entries, and saved by the store from then on (it lives as long as Home
    Assistant: the store saves it when Home Assistant stops)."""
    if (gate := hass.data.get(GATE)) is not None:
        return gate
    lock = hass.data.setdefault(_GATE_LOCK, asyncio.Lock())
    async with lock:
        if (gate := hass.data.get(GATE)) is not None:
            return gate
        catalogs = await async_web_catalogs(hass)
        store = gate_store(hass)
        # cloud_pauses before the binding (its rows of the access pause).
        await cloud_pause_store(hass).async_initialize()
        await store.async_initialize()
        gateways, accesses = _stored_accesses(hass)
        binding = store.bind_gate(GATE_NAME, gateways=gateways, accesses=accesses)
        gate = RequestGate(
            _policy(catalogs),
            restored=binding.restored,
            on_change=binding.changed,
        )
        binding.attach(gate)
        hass.data[GATE_BINDING] = binding
        hass.data[GATE] = gate
        return gate


async def async_new_key_gate(hass: HomeAssistant) -> RequestGate:
    """The gate of a new key, checked before it is saved (Plan 6.3): a gate
    of its own, without the store of the request gate, with the same lists
    as the gate of the stored accesses."""
    return RequestGate(_policy(await async_web_catalogs(hass)))


def _policy(catalogs: dict[GatewayKind, WebCatalog]) -> QuotaPolicy:
    """The policy of an Open Web API gate: the positive list and the PUT list
    of both pinned variants."""
    puts = frozenset().union(*(catalog.put_paths for catalog in catalogs.values()))
    return open_web_api_policy(gate_allowed(catalogs), puts, pinned_limits(catalogs))


def pinned_limits(
    catalogs: dict[GatewayKind, WebCatalog],
) -> Callable[[str], tuple[int, int] | None]:
    """The pinned write limit (quota, window) of a PUT path: the rule of the
    first variant that names one (Plan 3.10, the fallback of a cooldown)."""

    def limit(path: str) -> tuple[int, int] | None:
        for catalog in catalogs.values():
            found = catalog.write_limit(path)
            if found is not None:
                return found.quota, found.window
        return None

    return limit


def _stored_accesses(
    hass: HomeAssistant,
) -> tuple[list[str], list[tuple[str, str]]]:
    """The gateways and the accesses of every stored Open Web API access of
    this integration (what the store gives back to the gate)."""
    gateways: list[str] = []
    accesses: list[tuple[str, str]] = []
    for entry in hass.config_entries.async_entries(DOMAIN):
        if entry.version != STORAGE_VERSION:
            continue
        try:
            snapshot = load_configuration(
                entry.entry_id,
                entry.data,
                entry.options,
                version=entry.version,
                minor_version=entry.minor_version,
            )
        except ConfigurationError:
            continue
        mine = {
            key
            for key, connection in snapshot.connections.items()
            if connection.kind == OPEN_WEB_API_KIND
        }
        accesses.extend((entry.entry_id, key) for key in sorted(mine))
        for binding in snapshot.bindings.values():
            locator = binding.to_data().get("locator")
            value = locator.get("value") if isinstance(locator, dict) else None
            if binding.connection_id in mine and isinstance(value, str):
                gateways.append(value)
    return gateways, accesses


async def async_web_catalogs(hass: HomeAssistant) -> dict[GatewayKind, WebCatalog]:
    """The pinned catalogs, their tables imported in the import executor."""
    k40, k30 = await asyncio.gather(
        async_load_web_catalog(hass, K40_WEB), async_load_web_catalog(hass, K30_WEB)
    )
    return {GatewayKind.K40: k40, GatewayKind.K30: k30}


class AccessSettings:
    """The stored settings of an Open Web API access the coordinator reads."""

    def __init__(self, runtime: Any, connection_id: str) -> None:
        self.runtime, self.connection_id = runtime, connection_id

    def polling_profile(self) -> PollingProfile:
        """The polling profile of the access (standard without one), read
        from the configuration of the runtime."""
        try:
            options = section(self.runtime.snapshot.to_options(), "connections")[
                self.connection_id
            ]
        except KeyError:
            options = {}
        return polling_profile_from_options(
            options if isinstance(options, dict) else {}
        )


class OpenWebApiDriverFactory:
    """The connections of the Open Web API accesses of one entry."""

    def __init__(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry[Any],
        runtime: Callable[[], ConnectionRuntime],
    ) -> None:
        self.hass, self.entry, self.runtime = hass, entry, runtime

    def __call__(
        self, connection_id: str, record: StoredConnection
    ) -> OpenWebApiConnection:
        return OpenWebApiConnection(
            self.hass, self.entry, self.runtime(), connection_id, record
        )


class OpenWebApiConnection:
    """One Open Web API access (see the module docstring)."""

    def __init__(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry[Any],
        runtime: ConnectionRuntime,
        connection_id: str,
        record: StoredConnection,
    ) -> None:
        self.hass, self.entry, self.runtime = hass, entry, runtime
        self.connection_id = connection_id
        credentials = record.to_data().get("credentials")
        key = credentials.get("api_key") if isinstance(credentials, dict) else None
        if not isinstance(key, str) or not key:
            raise SourceFailure(ConnectionPhase.UNSUPPORTED)
        self._key = SecretValue(key)
        self._epoch = record.auth_epoch
        self.provider: OpenWebApiProvider | None = None
        self.gate: RequestGate | None = None
        self._confirm: asyncio.TimerHandle | None = None
        # The running confirmation of a held 401; cancelled when the access
        # closes, so it does not keep the list of gateways asked (OA-5a-N2).
        self._confirming: asyncio.Task[None] | None = None
        self._closed = False
        self._startup: StartupSession | None = None
        # The pinned catalogs (positive lists) per gateway type, once connected.
        self.catalogs: dict[GatewayKind, WebCatalog] = {}
        # The permission the listeners of the runtime saw last.
        self._shown_permission: str | None = "unknown"
        # RV-OA-5a-N4 W-1: the bindings whose plan had its first look at the
        # local inventory since this access started.
        self.local_looked: set[str] = set()

    def __repr__(self) -> str:
        return "<OpenWebApiConnection>"

    # ------------------------------------------------------------ driver
    async def connect(self) -> None:
        """Build client and provider; never waits for the network."""
        catalogs = await async_web_catalogs(self.hass)
        gate = await async_open_web_api_gate(self.hass)
        integration = await async_get_integration(self.hass, DOMAIN)
        client = OpenWebApiClient(
            async_get_clientsession(self.hass),
            self._key,
            allowed=gate_allowed(catalogs),
            user_agent=user_agent(str(integration.version or "")),
            epoch=self._epoch,
            header_listener=gate.observe,
            request_guard=gate.require_ticket,
            key_expired=self.key_expired,
        )
        self.gate, self.catalogs = gate, catalogs
        entry_id, store = self.entry.entry_id, gate_store(self.hass)
        if (binding := self.hass.data.get(GATE_BINDING)) is not None:
            # The row of this access for the access pause (cloud_pauses).
            binding.add_access(entry_id, self.connection_id)
        permission = store.permission(entry_id, self.connection_id, self._epoch)
        # ON-2 P10: the facts of the notes of this key epoch (unknown without).
        ended, unsupported = store.access_facts(
            entry_id,
            self.connection_id,
            self._epoch,
            self._gateways_of_bindings().values(),
        )
        self.provider = OpenWebApiProvider(
            client,
            gate,
            access=access_scope(entry_id, self.connection_id),
            allowed_by_kind={kind: item.allows for kind, item in catalogs.items()},
            key_expired=self.key_expired,
            restored={
                "version": PROVIDER_SNAPSHOT_VERSION,
                "epoch": self._epoch,
                "permission": permission,
                "ended": ended,
                "unsupported": unsupported,
            },
            on_change=self._permission_changed,
            on_state=self._provider_changed,
        )

    def source(self, binding_id: str, binding: StoredBinding) -> SourceDriver:
        """The runtime source of a binding: the neutral cloud source with the
        coordinator of the Open Web API (OA-5a). Dark until the registry row
        offers the kind (OA-ON): until then a binding does not start."""
        if not source_offered():
            raise SourceFailure(ConnectionPhase.UNSUPPORTED)
        return OpenWebApiSource(self, binding_id, binding)

    def startup_finished(self, binding_id: str) -> None:
        """The start of a binding's source is over (``SourceConnection``)."""
        self.startup.mark_setup_complete()

    async def gateways(self) -> tuple[Gateway, ...]:
        """The gateways of the key the Open Web API serves (kept for an hour,
        shared by the sources)."""
        entries = await self._provider().list_gateways()
        return tuple(
            Gateway(entry.gateway_id, device_type=entry.gateway_type)
            for entry in entries
            if entry.offered
        )

    def resource_client(self, gateway_id: str) -> OpenWebApiResourceClient:
        """The resource client of one gateway (every request through the gate)."""
        return self._provider().resource_client(gateway_id)

    def catalog(self, gateway: Gateway) -> WebCatalog | None:
        """The positive list of a gateway's type (K40 for a type not known)."""
        return self.catalogs.get(
            gateway_kind(gateway.device_type), self.catalogs.get(GatewayKind.K40)
        )

    def discovery(
        self,
        gateway: Gateway,
        inventory: DiscoveryInventory,
        answered: Callable[[Mapping[str, Resource]], None] | None = None,
    ) -> OpenWebApiDiscovery | None:
        """The discovery of one gateway through this access (plan 3.11): its
        progress in the store of the request gate per key epoch, what it finds
        into the inventory with the origin of the Open Web API and to
        ``answered`` (at the time of its answer, OA-LL-N2)."""
        catalog = self.catalog(gateway)
        if catalog is None:
            return None
        provider, gateway_id = self._provider(), gateway.gateway_id
        progress = GateStoreProgress(
            gate_store(self.hass),
            self.entry.entry_id,
            self.connection_id,
            self._epoch,
            gateway_id,
        )

        def found(resources: Mapping[str, Resource]) -> None:
            inventory.record(gateway, resources, origin=ORIGIN_OPEN_WEB_API)
            if answered is not None:
                answered(resources)

        def searched(nothing: bool) -> None:
            provider.note_search(gateway_id, all_not_found=nothing)

        return OpenWebApiDiscovery(
            provider,
            catalog,
            gateway_id,
            progress,
            series_paths=[series.path for series in ALL_SERIES],
            on_found=found,
            note_search=searched,
            held=lambda: inventory.resources(gateway_id),
            refused=lambda: inventory.refused(gateway_id).keys(),
        )

    @callback
    def rebuild_read_plan(self, binding_id: str, reason: str) -> bool:
        """Plan 3.9 (RV-OA-5a W5): the one way to a new read plan: the source
        of the binding starts anew and its new coordinator computes the plan
        (``OpenWebApiSource.read_plan``). Reasons: the first complete
        discovery (``REBUILD_DISCOVERY``), q of the gateway other than the
        plan's for 24 h (``REBUILD_QUOTA``) and a change between O and OL
        (``REBUILD_LOCAL_READINGS``, the hook of OA-RES). The start follows
        after the running cycle; False when the binding has no published
        source."""
        if self._closed:
            return False
        context = self.runtime.source_context(binding_id)
        if context is None:
            return False

        def restart() -> None:
            if self._closed or self.runtime.source_context(binding_id) is not context:
                return
            _LOGGER.debug("The read plan of a binding is computed anew (%s)", reason)
            # K-4 (RV-OA-5a-N4): the view stays shown until the new source
            # publishes, with the values read so far.
            previous = self.runtime.source_data(binding_id)
            if isinstance(previous, OpenWebApiCoordinator):
                previous._handing_over = True
            self.runtime.restart_source(context, keep_view=True)

        self.hass.loop.call_soon(restart)
        return True

    def quota(self, gateway_id: str) -> int:
        """q of a gateway: from its last header, else the pin (Plan 3.7)."""
        view = None if self.gate is None else self.gate.view(gateway_id)
        return FALLBACK_QUOTA if view is None else view.quota

    @property
    def configuration(self) -> AccessSettings:
        """The stored settings of this access (its polling profile)."""
        return AccessSettings(self.runtime, self.connection_id)

    @property
    def startup(self) -> StartupSession:
        """The start-up reads of the gateways of this access's bindings."""
        if self._startup is None:
            self._startup = StartupSession(
                tuple(sorted(set(self._gateways_of_bindings().values())))
            )
        return self._startup

    async def close(self) -> None:
        self._closed = True
        if self._confirm is not None:
            self._confirm.cancel()
            self._confirm = None
        if self._confirming is not None:
            self._confirming.cancel()
            self._confirming = None

    # ------------------------------------------------------------ facets
    @property
    def permission(self) -> str | None:
        """What the key may do (Plan 3.13), for the status and diagnostics."""
        return None if self.provider is None else self.provider.permission

    @property
    def quota_level(self) -> str | None:
        """The worst budget level of the gateways of this access."""
        gate = self.gate
        if gate is None:
            return None
        found = [
            view.level
            for gateway_id in self._gateways_of_bindings().values()
            if (view := gate.view(gateway_id)) is not None
        ]
        return max(found, key=LEVELS.index).value if found else None

    @property
    def auth_required(self) -> bool:
        """A confirmed 401: the key needs renewal (Home Assistant's
        reauthentication starts once a source of the access reports it)."""
        return self.provider is not None and self.provider.phase is Phase.AUTH_REQUIRED

    def key_expired(self) -> bool:
        """Whether the stored expiry date of the key (option ``key_expiry``)
        has passed; the only source of the category "expired"."""
        try:
            options = section(self.runtime.snapshot.to_options(), "connections")
            value = options[self.connection_id].get("key_expiry")
            return isinstance(value, str) and date.fromisoformat(value) < date.today()
        except KeyError, ValueError:
            return False

    def key_diagnostics(self) -> dict[str, object]:
        """The diagnostics of the access (no key, no gateway ID); sends nothing."""
        if self.provider is None:
            return {"phase": "connecting"}
        return self.provider.diagnostics()

    # ------------------------------------------------------------ internals
    def _provider(self) -> OpenWebApiProvider:
        if self.provider is None or self._closed:
            raise SourceStopped()
        return self.provider

    def _gateways_of_bindings(self) -> dict[str, str]:
        """Binding -> gateway of every binding of this access."""
        found: dict[str, str] = {}
        for key, binding in self.runtime.snapshot.bindings.items():
            if binding.connection_id != self.connection_id:
                continue
            locator = binding.to_data().get("locator")
            value = locator.get("value") if isinstance(locator, dict) else None
            if isinstance(value, str):
                found[key] = value
        return found

    @callback
    def _permission_changed(self, urgent: bool) -> None:
        """The permission of the key changed: the store of the request gate
        keeps it for this key epoch (saved at once)."""
        provider = self.provider
        if provider is None or self._closed:
            return
        gate_store(self.hass).set_permission(
            self.entry.entry_id,
            self.connection_id,
            provider.epoch,
            provider.permission,
        )

    @callback
    def _provider_changed(self) -> None:
        """The provider changed a phase, a binding state or the permission."""
        provider = self.provider
        if provider is None or self._closed:
            return
        for binding_id, gateway_id in self._gateways_of_bindings().items():
            self.runtime.note_binding_state(
                binding_id, provider.binding_state(gateway_id)
            )
        # ON-2 P10: the facts of the notes outlast a reload and a restart.
        ended, unsupported = provider.facts()
        gate_store(self.hass).set_access_facts(
            self.entry.entry_id,
            self.connection_id,
            provider.epoch,
            ended=ended,
            unsupported=unsupported,
        )
        if provider.permission != self._shown_permission:
            # Capabilities and reasons follow the permission at once, without
            # writing the entry (OA-U-23).
            self._shown_permission = provider.permission
            self.runtime.view_changed()
        self._schedule_confirmation()

    def _schedule_confirmation(self, *, again: bool = False) -> None:
        """A held 401 is confirmed by a timer once it is due; a confirmation
        that could not be sent (held back) is planned again (RV-OA-4a K-4),
        not before ``CONFIRM_RETRY_SECONDS``."""
        provider = self.provider
        due = None if provider is None else provider.confirmation_in()
        if self._confirm is not None:
            self._confirm.cancel()
            self._confirm = None
        if due is None or self._closed:
            return
        if again:
            due = max(due, CONFIRM_RETRY_SECONDS)

        async def confirm_key(provider: OpenWebApiProvider) -> None:
            await provider.async_confirm_key()
            if provider.holding and not self._closed:
                self._schedule_confirmation(again=True)

        def confirm() -> None:
            self._confirm = None
            if provider is not None and not self._closed:
                self._confirming = self.hass.async_create_background_task(
                    confirm_key(provider),
                    "home_comfort_open_web_api_confirm",
                    eager_start=False,
                )

        self._confirm = self.hass.loop.call_later(due + 0.1, confirm)


class OpenWebApiSource(ManagedCloudSource):
    """The runtime source of an Open Web API binding: the provider hooks of
    the neutral cloud source (Plan 3.3) for one gateway (OA-5a). It starts
    from the stored inventory without waiting for the network, also not for
    the list of gateways (Plan 3.9, AK-58); the first read follows in the
    background."""

    connection: OpenWebApiConnection

    def _client(self, gateway_id: str) -> Any:
        return self.connection.resource_client(gateway_id)

    def _coordinator(self, client: Any, gateway: Gateway) -> OpenWebApiCoordinator:
        coordinator = OpenWebApiCoordinator(self, client, gateway)
        coordinator.follow_cadence()
        # K-4: the view of the previous source of a new read plan.
        coordinator.carry_over(self.connection.runtime.retained_data(self.binding_id))
        return coordinator

    def _plant_coordinator(
        self, coordinator: object
    ) -> TypeGuard[ManagedPointTCoordinator]:
        return isinstance(coordinator, ManagedPointTCoordinator)

    def _inventory_view(
        self, gateway_id: str, gateway: Gateway
    ) -> ManagedPointTCoordinator | None:
        return OpenWebApiCoordinator(self, self._client(gateway_id), gateway)

    def _startup_failed(self, coordinator: Any) -> None:
        raise SourceFailure()

    async def _gateways(
        self, gateway_id: str, inventory: DiscoveryInventory
    ) -> tuple[Gateway, ...]:
        """The stored gateway at once while the list is asked in the
        background; the list itself only without a stored inventory."""
        stored = inventory.startup_gateways((gateway_id,))
        if stored is None:
            return await self.connection.gateways()
        self._background(
            self.connection.gateways(), "home_comfort_open_web_api_gateways"
        )
        return stored

    def rebuild_read_plan(self, reason: str) -> bool:
        """A new read plan: this source starts anew (RV-OA-5a W5)."""
        return self.connection.rebuild_read_plan(self.binding_id, reason)

    @property
    def has_local_access(self) -> bool:
        """Whether the plant of the binding has a local access (OL) or not (O)."""
        local = LocalSelection(self.connection.runtime, self.binding.target_id)
        return local.has_local_access

    def local_look_due(self) -> bool:
        """RV-OA-5a-N4 W-1: whether the plan of this OL binding still gets
        its first look at the local inventory in this access: once after
        every start of the access (the local source publishes its inventory
        after the cloud plan is built and measures how punctually it reads);
        False in O and for a plan that reads the paired readings anyway."""
        plan, has_local = self._base_plan()
        return (
            has_local
            and plan.paired_reads is PairedReads.SKIP_WHILE_LOCAL
            and self.binding_id not in self.connection.local_looked
        )

    def local_published(self) -> bool:
        """Whether a local source of the plant published its inventory."""
        selection = LocalSelection(self.connection.runtime, self.binding.target_id)
        return selection.offered_paths() is not None

    def local_looked(self) -> None:
        """The first look of this binding is done (W-1): later changes of the
        paired readings follow LOCAL_REBUILD_SECONDS."""
        self.connection.local_looked.add(self.binding_id)

    def _base_plan(self) -> tuple[ReadPlan, bool]:
        """The plan of the table (profile, local readings or not) and whether
        the plant has a local access (OL) or not (O)."""
        connection = self.connection
        profile = connection.configuration.polling_profile().value
        has_local = self.has_local_access
        return open_web_api_read_plan(profile, local=has_local), has_local

    def _resources(
        self, gateway: Gateway, resources: Mapping[str, Resource] | None
    ) -> Mapping[str, Resource]:
        if resources is not None:
            return resources
        if self._inventory is None:
            return {}
        return self._inventory.resources(gateway.gateway_id)

    def plan_counts(
        self, gateway: Gateway, resources: Mapping[str, Resource] | None = None
    ) -> Counter[PollGroup]:
        """The paths per group the plan counts: of the stored inventory (or
        ``resources``) the ones the access offers; in OL without the paired
        readings the cloud does not read while their local value is valid
        (RV-OA-5a W2; which ones: ``local_skipped``)."""
        resources = self._resources(gateway, resources)
        catalog = self.connection.catalog(gateway)
        skipped = self.local_skipped(gateway, resources)
        return Counter(
            poll_group(resource)
            for path, resource in resources.items()
            if (catalog is None or catalog.allows("GET", path)) and path not in skipped
        )

    def local_skipped(
        self, gateway: Gateway, resources: Mapping[str, Resource] | None = None
    ) -> frozenset[str]:
        """B2 (plan 3.9, OA-5a-N4): the paths of the inventory (or
        ``resources``) the cloud skips in OL, as the coordinator does
        (``_served_period``): paired readings that are no counter, cannot be
        adjusted through the cloud and are no cloud copy a control or a
        calculation reads (``_CLOUD_COPY_IN_USE``), and only those the local
        access gives by its inventory (``LocalSelection.offered_paths``).
        Empty in O and while the local access has published no inventory:
        then every paired reading counts (the plan reads less, never more)."""
        plan, has_local = self._base_plan()
        if not has_local or plan.paired_reads is not PairedReads.SKIP_WHILE_LOCAL:
            return frozenset()
        offered = LocalSelection(
            self.connection.runtime, self.binding.target_id
        ).offered_paths()
        if not offered:
            return frozenset()
        return frozenset(
            path
            for path, resource in self._resources(gateway, resources).items()
            if path in offered
            and eligible_path(path)
            and not resource.metadata.writable
            and _CLOUD_COPY_IN_USE.match(path) is None
        )

    def read_plan(
        self, gateway: Gateway, counts: Counter[PollGroup] | None = None
    ) -> ReadPlan:
        """The read plan of the binding, computed when its coordinator is
        built (Plan 3.9; a new one only with a new start of the source,
        ``rebuild_read_plan``): the plan of the table, the paths per group
        (``plan_counts``) and q of the gateway."""
        if counts is None:
            counts = self.plan_counts(gateway)
        return apply_read_plan(
            self._base_plan()[0], counts, self.connection.quota(gateway.gateway_id)
        )


class OpenWebApiCoordinator(ManagedPointTCoordinator):
    """The coordinator of an Open Web API binding: the plant coordinator
    with the read plan of the binding (no branch on the kind of access), the
    discovery of the Open Web API (plan 3.11), its positive list and its
    write path (plan 3.10, write_service.py)."""

    inventory_origin = ORIGIN_OPEN_WEB_API
    # K-4 (RV-OA-5a-N4): this coordinator hands its view over to the new
    # source of a new read plan (``ManagedPointTCoordinator.hand_over``,
    # ``carry_over``).
    # K-6: since when the paired readings equal the plan's again.
    _local_equal_since: float | None = None
    # RV-OA-LL round 12: whether this source took over the inventory's
    # refusals (``_refused``).
    _refused_loaded = False
    # DEV-NAME (option 1b): the paths found whose new entity waits for the
    # facts of its name (``_hold_for_names``), with the time of the value
    # found (None: a stored description, no reading); those the last search
    # of missing parts brought once their facts were known. Replaced, never
    # changed in place.
    _named_later: Mapping[str, tuple[Resource, datetime | None]] = MappingProxyType({})
    _released: Mapping[str, datetime | None] = MappingProxyType({})
    # The roots of the names those open facts decide (``names_open``).
    _names_open: frozenset[str] = frozenset()

    def __init__(self, source: OpenWebApiSource, client: Any, gateway: Gateway) -> None:
        # B2 (OA-5a-N4): the paired readings the plan leaves to the local
        # access, and since when the local inventory gives others; W-1:
        # whether the plan was built without that inventory, and since when
        # it is there.
        self._built_skipped = source.local_skipped(gateway)
        self._local_since: float | None = None
        self._local_pending = source.local_look_due()
        self._local_known_since: float | None = None
        # OA-LL-N2: when the running discovery first answered each path.
        self._answered_at: dict[str, float] = {}
        # RV-OA-LL round 12: the refused paths asked again, with their count
        # of attempts before (until their answer), and those of them without
        # a resource before.
        self._requeried: dict[str, int] = {}
        self._requery_added: set[str] = set()
        # RV-OA-LL round 13: the paths the Open Web API answered in this
        # source, and whether the running discovery found any since the last
        # cycle.
        self._cloud_answered: set[str] = set()
        self._found_now = False
        self._built_counts = source.plan_counts(gateway)
        self._plan = source.read_plan(gateway, self._built_counts)
        self._plan_quota = source.connection.quota(gateway.gateway_id)
        self._owa_source = source
        super().__init__(cast(Any, source), client, gateway)
        # Paths refused without any answer (a disturbance?), for the gateway.
        self._doubtful = self.hass.data.setdefault(DOUBTFUL, {}).setdefault(
            gateway.gateway_id, {}
        )
        # Plan 3.9: the option "local values" counts as on while paired
        # readings are skipped (LocalSelection.enabled, one place).
        if self.local_selection is not None:
            self.local_selection.paired_reads = self._plan.paired_reads
        self._wire_writes(source.connection.catalog(gateway), client)
        self._discovery: OpenWebApiDiscovery | None = None
        self._held_at: float | None = None
        # RV-OA-5a W5: why the plan is computed anew, since when q differs
        # from the plan's, and whether the new start was asked for.
        self._rebuild_reason: str | None = None
        self._quota_since: float | None = None
        self._rebuild_asked = False
        # RV-OA-5a-N3 W-1: the type of the first unexpected error of the
        # probe in the current or last outage (diagnostics), and whether the
        # current outage logged it (once, as a warning with its traceback).
        self._probe_error: str | None = None
        self._probe_error_logged = False

    def plan_for(self, polling_profile: PollingProfile) -> ReadPlan:
        return self._plan

    def follow_cadence(self) -> None:
        """OA-5a-N3 B3 (Plan 3.7, 3.9): the gate spaces the readings of this
        gateway by the plan the running coordinator was built with (a new
        plan comes with a new coordinator, ``rebuild_read_plan``): its main
        interval, the wake-up of the cycle (60 s: a reading is due from its
        spacing minus half a wake-up, as the cycle wakes at most one minute
        after a deadline) and whether the plant has local readings (OL: in
        critical no main readings from the cloud). The view from the
        inventory never polls and leaves the gate as it is."""
        gate = self._owa_source.connection.gate
        if gate is None:
            return
        plan = self._plan
        gate.set_cadence(
            self.gateway.gateway_id,
            plan.intervals[PollGroup.FAST].total_seconds(),
            wake_interval=plan.wake_interval.total_seconds(),
            local_readings=self._owa_source.has_local_access,
        )

    def _record_gateway_recovery(self, now_monotonic: float) -> None:
        """AK-63 (RV-OA-5a-N3 W-2): the return of the gateway after an outage
        is one info line, Home Assistant's "Fetching ... data recovered"; the
        line of the breaker ("circuit breaker closed") is a debug message
        here. Otherwise the recovery of the plant coordinator as it is: the
        new search of parts after an outage (X148) under the same condition.
        The app cloud, the local and the iCom access keep both lines
        (decided: stays, OA-5a-N4-S06)."""
        since, self._circuit_outage_since = self._circuit_outage_since, None
        super()._record_gateway_recovery(now_monotonic)
        if since is not None:
            _LOGGER.debug(
                "The gateway answers again; the circuit breaker closed after "
                "%.0f seconds",
                max(0.0, now_monotonic - since),
            )
            self.discovery_recovery.restart(now_monotonic)

    def diagnostics_summary(self) -> dict[str, object]:
        """The summary of the plant coordinator and the type of the first
        unexpected error of the probe in the current or last outage (no
        message: RV-OA-5a-N3 W-1)."""
        return {**super().diagnostics_summary(), "probe_error": self._probe_error}

    def cloud_signals_apply(self) -> bool:
        """X143 under the Open Web API (OA-ON-1): the signal list of a K30/K40
        is read only where the active access offers /signals in a bulk query
        (``offered_path``, as the fault-resource discovery); its positive
        list does not, so nothing asks its client for it (the client refused
        it before sending, quietly, and the series counted a failure)."""
        offered = self.offered_path
        return super().cloud_signals_apply() and (
            offered is None or offered(SIGNALS_PATH)
        )

    def _rebuild_poll_groups(self, unread: frozenset[str] | None = None) -> None:
        """OA-PRIV (plan 3.19): a private path (``is_private_path``: an
        address, an identifier, network data of the gateway) is no part of
        the groups of the Open Web API unless an enabled entity reads it
        (the opt-in diagnostics of the Wi-Fi, R-39): the discovery reads it
        once, no cycle reads it again, which saves quota. The app cloud
        reads as before. R-39 holds for every source: an enabled opt-in
        diagnostic is read periodically (``_read_opted_in``)."""
        super()._rebuild_poll_groups(unread)
        self._drop_private_reads()

    def _drop_private_reads(self) -> None:
        """OA-PRIV: the private paths without an enabled entity leave the
        groups (after every rebuild of the groups)."""
        quiet = self._private_unread()
        if quiet:
            self._paths_by_group = {
                group: tuple(path for path in paths if path not in quiet)
                for group, paths in self._paths_by_group.items()
            }
        self._read_opted_in(quiet)

    def _read_opted_in(self, quiet: frozenset[str]) -> None:
        """R-39 under the Open Web API: an enabled opt-in diagnostic whose
        path the catalog reads only at the start (the Wi-Fi addresses) is
        read with the hourly readings (the first time with the start reads
        of the reload that enabling an entity starts). Its value is never
        stored, so the enabled entity would otherwise stay without a
        reading; a disabled one stays at the one reading of the discovery."""
        hourly = self._paths_by_group.get(PollGroup.HOURLY)
        if hourly is None:
            return
        grouped = {path for paths in self._paths_by_group.values() for path in paths}
        offered = self.offered_path
        opted = tuple(
            path
            for path in self.resources
            if is_opt_in_diagnostic_resource(path)
            and is_private_path(path)
            and path not in quiet
            and path not in grouped
            and (offered is None or offered(path))
        )
        if opted:
            self._paths_by_group = {
                **self._paths_by_group,
                PollGroup.HOURLY: (*hourly, *opted),
            }

    def _private_unread(self) -> frozenset[str]:
        """The private paths of the plant without an enabled entity."""
        private = [path for path in self.resources if is_private_path(path)]
        entry = getattr(self, "_config_entry", None)
        if not private or entry is None:
            return frozenset(private)
        wanted = registered_paths(
            self.hass, entry.entry_id, self.gateway.gateway_id, private, enabled=True
        )
        return frozenset(private).difference(wanted)

    def _merge_startup_resources(self, snapshots: dict[str, ResourceSnapshot]) -> None:
        """The groups of the start-up readings hold only what a cycle may ask
        in a bulk query (``offered_path``, OA-5a-FIX)."""
        super()._merge_startup_resources(snapshots)
        offered = self.offered_path
        if offered is not None:
            self._paths_by_group = {
                group: tuple(path for path in paths if offered(path))
                for group, paths in self._paths_by_group.items()
            }
        self._drop_private_reads()

    # ------------------------------------------------------------ writes
    def _wire_writes(self, catalog: Any, client: Any) -> None:
        """Plan 3.5, 3.10: the view reads the positive list and writes the
        PUT paths of the pin (a key without write permission writes
        nothing); one way (this client), read back after 3 s and 10 s, the
        read-back after 10 s with the readings of a due cycle."""
        self._views: tuple[ViewCapabilities, ViewCapabilities] | None = None
        self._view_read_only = False
        self._along: dict[str, tuple[Resource, float]] = {}
        # RV-OA-6 R3-W1: the readings taken along a cycle left out of its
        # bulk queries when it formed them.
        self._stock: dict[str, tuple[Resource, float]] = {}
        if catalog is not None:
            # A path outside the positive list is never asked (plan 3.11);
            # one the specification answers only alone (/system/basicInfo,
            # the recordings) is read by the discovery and the recordings,
            # never in a bulk query of a cycle (OA-5a-FIX).
            self.offered_path = lambda path: (
                catalog.allows("GET", path) and in_bulk_query(path)
            )
            self._views = (
                open_web_api_view(catalog.read_paths, catalog.put_paths),
                open_web_api_view(
                    catalog.read_paths, catalog.put_paths, read_only=True
                ),
            )
            self.view_capabilities = self._views[0]
        self.write_plan = OPEN_WEB_API_WRITE_PLAN
        self._write_service = WayWriteService(
            write_ways(ClientWay(client, self.gateway.gateway_id)),
            plan=self.write_plan,
            generation=self._write_generation,
            above_target=self._writes_above_target,
            bundle=self._due_reads,
            bundled=self._took_along,
            forget=self._forget_along,
        )

    def access_resources(
        self, resources: Mapping[str, Resource]
    ) -> Mapping[str, Resource]:
        """Plan 3.10: new controls only for the PUT paths of the pin (the
        local access of OL only reads); see control.track_control_entities."""
        views = self._views
        if views is None:
            return resources
        return writable_by(resources, views[0].gateway.writes)

    def writes_fingerprint(self) -> object:
        """What the accesses write: ``access_resources`` changes only with it."""
        views = self._views
        return None if views is None else views[0]

    def _due_reads(self) -> tuple[str, ...]:
        """Plan 3.10: the readings of the cycle due now that the read-back
        after 10 s takes along in its bulk query (one query of at most 10
        paths), only while the gate admits cycles as planned (level normal)."""
        gate = self._owa_source.connection.gate
        view = None if gate is None else gate.view(self.gateway.gateway_id)
        if view is None or view.level is not Level.NORMAL:
            return ()
        now = _plant_clock.monotonic()  # the clock of _next_update (RV-OA-6 K5)
        offered = self.offered_path
        due: list[str] = []
        for group in self._poll_intervals:
            if now + POLL_DUE_TOLERANCE_SECONDS < self._next_update.get(group, 0.0):
                continue
            read = self._progress(group, now)
            due += [
                path
                for path in self._paths_by_group.get(group, ())
                if path not in read
                and path in self.resources
                and (offered is None or offered(path))
                and not self._resource_is_paused(path, now)
            ]
        return tuple(dict.fromkeys(due))[: MAX_QUERY_PATHS - 1]

    def _took_along(self, found: Mapping[str, Resource]) -> None:
        now = _plant_clock.monotonic()
        self._along.update({path: (item, now) for path, item in found.items()})

    def _forget_along(self, _paths: Sequence[str]) -> None:
        """RV-OA-6 R4-W1, R5-W1: a change is sent. Every value taken along
        before it is older than the change: the changed path and the values
        the change moves, which the coordinator reads after it (the
        follow-up reads of a write). All of them go, from the stock of a
        running cycle as well; the cycle then reads them from the server
        after the change (at most one request more than without the
        bundling). What the read-back of this change takes along later is
        younger and stays."""
        self._along.clear()
        self._stock.clear()

    def _fresh_along(self) -> dict[str, tuple[Resource, float]]:
        """The readings taken along that still answer a cycle (15 s)."""
        now = _plant_clock.monotonic()
        self._along = {
            path: entry
            for path, entry in self._along.items()
            if now - entry[1] <= ALONG_VALID_SECONDS
        }
        return self._along

    def _cycle_chunks(self, paths: list[str], size: int) -> Iterable[tuple[str, ...]]:
        """RV-OA-6 K1: the readings taken along leave the cycle's bulk queries
        before they are formed (queries of their own, answered without a
        request); every bundling so saves up to one request. R3-W1: the
        decision is kept: the readings left out go to the stock of this
        cycle and answer it without a second check of their age, so the
        bundling never adds a request, except once when a change during the
        cycle clears the stock (at most one request). What the last cycle
        left in its stock goes back first (with its read time).

        OA-P-19: the paths of the groups with the shortest interval form the
        first queries (stable otherwise), so the readings deferred from
        groups of an hour never push the settings of the main interval out
        of the request of the main readings into one of the settings, which
        the gate spaces by an hour in critical."""
        for path, entry in self._stock.items():
            self._along.setdefault(path, entry)
        along = self._fresh_along()
        self._stock = {path: along.pop(path) for path in paths if path in along}
        interval = {
            path: self._group_interval(group).total_seconds()
            for group, items in self._paths_by_group.items()
            for path in items
        }
        rest = sorted(
            (path for path in paths if path not in self._stock),
            key=lambda path: interval.get(path, 0.0),
        )
        return (
            *super()._cycle_chunks(list(self._stock), size),
            *super()._cycle_chunks(rest, size),
        )

    async def _async_read_chunk(
        self, chunk: Sequence[str], groups: tuple[PollGroup | None, ...]
    ) -> tuple[BatchItemResult, ...]:
        """Plan 3.10: what the read-back of a change took along answers its
        part of a bulk query of the cycle after it; only the rest is asked.
        Such a value counts as read at the time of the cycle although it is
        older: up to 15 s (ALONG_VALID_SECONDS) plus the time the cycle has
        run since its queries were formed (the stock, RV-OA-6 K4, R3-W1).
        If the rest fails, the values taken answer a later cycle (R3-K1)."""
        stock = {path: self._stock.pop(path) for path in chunk if path in self._stock}
        fresh = self._fresh_along()
        taken = {
            **stock,
            **{path: fresh.pop(path) for path in chunk if path in fresh},
        }
        rest = [path for path in chunk if path not in taken]
        try:
            found = await super()._async_read_chunk(rest, groups) if rest else ()
        except BaseException:
            for path, entry in taken.items():
                self._along.setdefault(path, entry)
            raise
        gateway_id = self.gateway.gateway_id
        return (
            *(
                BatchItemResult(gateway_id, path, 200, taken[path][0])
                for path in chunk
                if path in taken
            ),
            *found,
        )

    async def _async_probe_while_unavailable(
        self, due_groups: tuple[PollGroup, ...], now_monotonic: float
    ) -> None:
        """Plan 3.9 (RV-OA-5a W1): past the hold limit one read of the probe
        path of the plan replaces each main cycle and the due groups keep
        their pace; nothing else is read in its wake-ups (no probes of failed
        paths, no early or follow-up reads). Once it answers the cycle goes
        on as planned."""
        self._advance_groups(due_groups, now_monotonic)
        if PollGroup.FAST not in due_groups:
            self._cycle_idle = True
            raise IdleAfterFailure("Unavailable: the probe waits for the main interval")
        path = self.read_cycle.take_unavailable_probe()
        assert path is not None  # unavailable only with a probe path
        try:
            # OA-5a-N3 B1: one single GET (the client never reads the probe
            # path in a bulk query), purpose probe_recovery.
            with self.read_cycle.request((None,), (path,)):
                await self.client.get_resource(self.gateway.gateway_id, path)
        except RequestDeferred as err:
            self._cycle_idle = True
            raise IdleAfterFailure("The gate held the probe back") from err
        except AuthenticationError as err:
            raise ConfigEntryAuthFailed from err
        except PointTError as err:
            if getattr(err, "status", None) not in PROBE_ANSWERED:
                self._cloud_refusal(err)
                result = _pointt_result(err)
                raise UpdateFailed(
                    f"The probe of an unavailable gateway failed ({result})"
                ) from err
        except Exception as err:
            # Any other error is one failed refresh for the outage log (one
            # error line per outage), not a traceback in every main interval;
            # the first of an outage is a warning with its traceback (a fault
            # of the program stays visible, RV-OA-5a-N3 W-1), its type goes to
            # the diagnostics.
            name = type(err).__name__
            level = logging.DEBUG if self._probe_error_logged else logging.WARNING
            if not self._probe_error_logged:
                self._probe_error_logged = True
                self._probe_error = name
            _LOGGER.log(
                level, "The probe of an unavailable gateway failed", exc_info=True
            )
            raise UpdateFailed(
                f"The probe of an unavailable gateway failed ({name})"
            ) from err
        self._probe_error_logged = False
        self.read_cycle.recovered()

    def _follow_permission(self) -> None:
        """The view follows what the key may do (the first 403 on a PUT)."""
        views = self._views
        read_only = self._owa_source.connection.permission == "read_only"
        if views is not None and read_only != self._view_read_only:
            self._view_read_only = read_only
            self.view_capabilities = views[1 if read_only else 0]

    def control_context(self) -> Any:
        self._follow_permission()
        return super().control_context()

    def _write_generation(self) -> object:
        """The generation of the way: the source of the binding and the key
        epoch; a change in between is never confirmed over the old way."""
        connection = self._owa_source.connection
        provider = connection.provider
        return (
            connection.runtime.source_context(self._owa_source.binding_id),
            None if provider is None else provider.epoch,
        )

    def _writes_above_target(self) -> bool:
        gate = self._owa_source.connection.gate
        return gate is not None and gate.write_target_exceeded(self.gateway.gateway_id)

    def write_paused_until(self) -> float | None:
        """The wall time the pause of the gateway ends (its message)."""
        gate = self._owa_source.connection.gate
        return None if gate is None else gate.paused_until(self.gateway.gateway_id)

    def write_cooldown_until(self, path: str) -> float | None:
        """The wall time the cooldown of a written path ends (its message)."""
        gate = self._owa_source.connection.gate
        return (
            None if gate is None else gate.cooldown_until(self.gateway.gateway_id, path)
        )

    async def async_write_control(
        self,
        path: str,
        value: str | float,
        policy: Any,
        *,
        expected: tuple[Resource, ...] = (),
        fresh: tuple[Resource, ...] = (),
    ) -> Resource:
        """Plan 3.10: a change the access does not take is refused before any
        request; the others hold the write lock of the plant (hook OA-RES)
        and ask the gate with the purpose write."""
        self._follow_permission()
        if (blocked := self.view_capabilities.blocked_by_access(path)) is not None:
            raise WriteBlocked(blocked)
        target = self._owa_source.binding.target_id or self.name
        async with write_locked(self.hass, target):
            with request_purpose(Purpose.WRITE):
                return await super().async_write_control(
                    path, value, policy, expected=expected, fresh=fresh
                )

    async def _async_read_write_guards(
        self,
        expected: tuple[Resource, ...],
        optional: frozenset[str] = frozenset(),
        local: Any = None,
    ) -> dict[str, Resource]:
        """Plan 3.10: the guards outside their validity in one bulk query."""
        if local is not None:
            return await super()._async_read_write_guards(expected, optional, local)
        return await read_guards(self, expected, optional, self.client)

    async def _discover_resources(self, **options: Any) -> dict[str, Resource]:
        """Plan 3.11: the discovery of the Open Web API instead of the app's.
        It goes on from its progress and runs again weekly, after a firmware
        change and on request (``fresh``, RV-OA-5b K3); before that it sends
        nothing and the stored descriptions stand, only those of paths of the
        positive list (P12: the app's description of a path the Open Web API
        does not offer would show its last value as a fresh reading, a control
        with it would refuse every change; its entity stays, unavailable) and
        not refused ones (OA-ON-2-S03). A search for missing parts
        (``rediscovery``) gets only what a run found, also what it found
        before the gate held it back (level low asks only the core parts;
        RV-OA-LL round 20 H-R20-1)."""
        discovery = self._open_discovery()
        if discovery is None:
            raise PointTError("The discovery of the Open Web API is not ready")
        result = await discovery.async_run(fresh=bool(options.get("fresh")))
        if result.state == "deferred" and not (
            options.get("rediscovery") and result.found
        ):
            raise RequestDeferred("The gate held the discovery back")
        if result.state == "failed":
            raise PointTError(f"The discovery ended early: {result.reason}")
        refused = self._refused()
        taken_back = refused.intersection(result.found)
        for path in taken_back:
            refused.discard(path)
            self._negative_until.pop(path, None)
        if taken_back and self.inventory is not None:
            self.inventory.release_refused(self.gateway.gateway_id, taken_back)
        self._note_discovery_refusals(result)
        offers = self.view_capabilities.gateway.offers
        stored = {
            path: resource
            for path, resource in (
                self.inventory.resources(self.gateway.gateway_id)
                if self.inventory
                else {}
            ).items()
            if path not in refused and offers(path)
        }
        discovered = {**stored, **self._opted_in_shown(stored), **result.found}
        if result.state == "complete" and result.found:
            self._plan_after_discovery(discovered, result.shape)
        if not options.get("rediscovery"):
            return self._hold_for_names(discovered)
        # DEV-NAME: a path held for its name comes with the run of the search
        # that answers the facts of its name, with the value found before
        # (shown within its validity, ``_async_recover_missing``).
        before = self._named_later
        found = self._hold_for_names(
            {**{path: item[0] for path, item in before.items()}, **result.found}
        )
        self._released = {
            path: item[1]
            for path, item in before.items()
            if path in found and path not in result.found
        }
        return found

    def _open_discovery(self) -> OpenWebApiDiscovery | None:
        """The discovery of this source (built once the inventory is there)."""
        if self._discovery is None and self.inventory is not None:
            self._discovery = self._owa_source.connection.discovery(
                self.gateway, self.inventory, answered=self._discovery_answered
            )
        return self._discovery

    def _hold_for_names(self, resources: Mapping[str, Resource]) -> dict[str, Resource]:
        """DEV-NAME (option 1b): a new entity is named only once the facts of
        its name are known (``discovery_partial._EVIDENCE``): while a wave
        left one of them open (``open_paths``), the paths whose names it
        decides wait without an entity. They stay in the inventory and are
        no part the discovery misses; the search of missing parts asks the
        open facts on its schedule and brings them with the run that
        answers them, or that takes a refusal of them as final (then the
        name is "Heat generator"). A path with a registered entity keeps it:
        its entity ID is fixed (P3). Returns the paths that do not wait."""
        discovery = self._open_discovery()
        roots = names_waiting(discovery.open_paths() if discovery is not None else ())
        self._names_open = roots
        waiting = {path for path in resources if waits_for_names(path, roots)}
        if waiting:
            # R6 (rare): a registered entity keeps its object and its entity
            # ID, but its shown name counts the heat sources shown, not the
            # held ones: with a new heat source held it can read "Heat pump"
            # instead of "Heat generator" until its next build (a new start,
            # ``_reconcile``). Counting held paths in the names would be a
            # second rule (P8).
            waiting.difference_update(
                registered_paths(
                    self.hass,
                    self._config_entry.entry_id,
                    self.gateway.gateway_id,
                    waiting,
                )
            )
        before, now = self._named_later, dt_util.utcnow()
        named: dict[str, tuple[Resource, datetime | None]] = {}
        for path in waiting:
            answered = self._answered_since(path, now)
            # Found before and not answered again: as it was found.
            kept = before.get(path) if answered is None else None
            named[path] = kept or (resources[path], answered)
        self._named_later = named
        return {path: item for path, item in resources.items() if path not in waiting}

    def _answered_since(self, path: str, now: datetime) -> datetime | None:
        """When the running discovery answered ``path``; None for a stored
        description it did not read."""
        answered = self._answered_at.get(path)
        if answered is None:
            return None
        return now - timedelta(seconds=max(0.0, _plant_clock.monotonic() - answered))

    @property
    def held_for_names(self) -> Collection[str]:
        """DEV-NAME: the paths this source found whose new entity waits for
        the facts of its name (``_hold_for_names``): the cloud delivers
        them, no local reading fills them as a gap."""
        return self._named_later.keys()

    @property
    def names_open(self) -> frozenset[str]:
        """DEV-NAME: the roots of the names whose facts this source has left
        open (``names_waiting``); the local-only sensors under them wait
        as well (``local_only_sensor``)."""
        return self._names_open

    async def _async_recover_missing(
        self, snapshots: dict[str, ResourceSnapshot]
    ) -> None:
        """DEV-NAME: a path held for its name that the search brings shows the
        value found before within its validity from its answer (as a value
        held in a wave, ``_held_in_doubt``), a stored description none."""
        await super()._async_recover_missing(snapshots)
        released, self._released = self._released, {}
        now = dt_util.utcnow()
        for path, answered in released.items():
            if (snapshot := snapshots.get(path)) is not None:
                snapshots[path] = (
                    _unread(snapshot)
                    if answered is None
                    else self._held_in_doubt(snapshot, answered, now)
                )

    def _note_discovery_refusals(self, result: DiscoveryResult) -> None:
        """RV-OA-LL round 14 (H-2, 0f Nr. 31, 33, P12): a path of the app's
        stored description the discovery got a refusal for (403, 404, 406)
        is refused by it under the rules of ``_note_refused``: only one the
        Open Web API never answered in this source, and only when the same
        run found other paths (a run without any find is a disturbance: the
        paths wait, ``_doubtful``). Otherwise its stored description stood
        for a find and showed the app's old value as a fresh reading until
        the first refusal of its own reading. Round 15: a refusal in a wave
        (X150, P21.9; the stored descriptions stand for good values, as in a
        cycle) refuses nothing either: those paths wait as well."""
        if self.inventory is None or not result.leaf_answers:
            return
        gateway_id = self.gateway.gateway_id
        inventory = self.inventory
        stored = inventory.resources(gateway_id)
        refused, waved = judged_refusals(result, stored)

        def app_paths(paths: set[str]) -> list[str]:
            return [
                path
                for path in sorted(paths)
                if path in stored
                and path not in result.found
                and path not in self._cloud_answered
                and inventory.origin(gateway_id, path) is None
            ]

        self._doubt(app_paths(waved))
        refusals = app_paths(refused)
        if result.found:
            self._refuse(refusals)
        else:
            self._doubt(refusals)

    def _doubt(self, paths: Iterable[str]) -> None:
        """0f Nr. 31: these paths are in doubt from now on, unless they are
        already (the doubt keeps the time it began)."""
        now = dt_util.utcnow()
        for path in paths:
            self._doubtful.setdefault(path, now)

    def _refuse(self, paths: Sequence[str]) -> None:
        """OA-ON-2-S03, 0f Nr. 31, 33 (P12): the Open Web API refuses these
        paths of the app's description, for this gateway and over a new
        start; neither their stored description nor a value carried over
        from the app's view stands for them any more (``carry_over``
        leaves out the refused), whether a discovery or a cycle got the
        refusal (ON-3 finding B3)."""
        if not paths or self.inventory is None:
            return
        self._refused().update(paths)
        for path in paths:
            self._doubtful.pop(path, None)
        self.inventory.note_refused(self.gateway.gateway_id, paths)
        if not self._carried.keys().isdisjoint(paths):
            self._carried = {
                path: snapshot
                for path, snapshot in self._carried.items()
                if path not in paths
            }
            self._carried_ends = {
                path: self._carried_ends[path] for path in self._carried
            }

    def carry_over(self, previous: object) -> None:
        """K-4, P12 (RV-OA-LL round 10 point 3): a value of a path the Open
        Web API does not offer (outside its positive list) or refused is not
        carried over from the app's view: it would show the app's number up
        to HAND_OVER_LIMIT although this source never reads the path; its
        entity is unavailable from the first publication on (decision A).

        RV-OA-LL round 17: the source of a new read plan takes over also the
        values the source before it still carried over (the chain of K-4).
        Hint H: a change from the app's view begins without an old doubt."""
        super().carry_over(previous)
        if (
            isinstance(previous, ManagedPointTCoordinator)
            and previous._handing_over
            and previous.gateway.gateway_id == self.gateway.gateway_id
        ):
            if not isinstance(previous, OpenWebApiCoordinator):
                self._doubtful.clear()
            now = dt_util.utcnow()
            chained = {
                path: snapshot
                for path, snapshot in previous._carried.items()
                if path not in self._carried
                and previous._carried_shown(path, snapshot, now)
            }
            if chained:
                self._carried = {**chained, **self._carried}
                self._carried_ends = {
                    **{path: previous._carried_ends[path] for path in chained},
                    **self._carried_ends,
                }
        if not self._carried:
            return
        refused = self._refused()
        offers = self.view_capabilities.gateway.offers
        kept = {
            path: snapshot
            for path, snapshot in self._carried.items()
            if offers(path) and path not in refused
        }
        if len(kept) != len(self._carried):
            self._carried = kept
            self._carried_ends = {path: self._carried_ends[path] for path in kept}

    def _carried_shown(
        self, path: str, carried: ResourceSnapshot, now: datetime
    ) -> bool:
        """X150 (RV-OA-LL round 17): a read in vain that left its path in
        doubt (a wave: no answer of the Open Web API in that cycle) is no
        answer about the path; the value carried over stays shown up to its
        end, as a value of its own would be held in the wave (only a value,
        ``_wave_held``)."""
        if path not in self._doubtful or not _shows_value(carried.resource):
            return super()._carried_shown(path, carried, now)
        own = (self.data or {}).get(path)
        end = self._carried_ends.get(path)
        return (
            end is not None and now <= end and not (own is not None and own.available)
        )

    def _expected_resources(self) -> dict[str, Resource]:
        """OA-ON-2-S03: a refused path of the app's description is no part the
        discovery of the Open Web API misses (no search, no warning).
        RV-OA-LL round 18 F-2 (X150): the leaves a wave left open in the
        discovery are parts it misses: the bounded search of missing parts
        asks them again (``OpenWebApiDiscovery.open_paths``). DEV-NAME: a path
        held for its name is none either (``_hold_for_names``)."""
        refused = self._refused()
        opened = self._discovery.open_paths() if self._discovery is not None else ()
        expected = {
            **{path: Resource(path=path) for path in opened},
            **super()._expected_resources(),
        }
        return {
            path: resource
            for path, resource in expected.items()
            if path not in refused and path not in self._named_later
        }

    def _plan_discovery_recovery(
        self, discovered: dict[str, Resource], *, announce: bool = True
    ) -> None:
        """RV-OA-LL round 19 (c): the parts a wave left open in the discovery
        (``_expected_resources``) were never read: the search asks them on
        its schedule, and its warning names them among the parts that could
        not be read during discovery (``late``, X128), not as previously
        known (P4, P8)."""
        super()._plan_discovery_recovery(discovered, announce=False)
        recovery = self.discovery_recovery
        opened = recovery.missing.keys() & set(
            self._discovery.open_paths() if self._discovery is not None else ()
        )
        if opened:
            recovery.plan(
                recovery.missing,
                recovery.reference_resources,
                _plant_clock.monotonic(),
                announce=False,
                late=recovery.late | opened,
                known=recovery.known,
            )
        if announce:
            recovery.announce()

    def start_from_inventory(
        self, resources: dict[str, Resource], **options: Any
    ) -> None:
        """P12 (RV-OA-LL round 10 point 3, round 12): a start from the stored
        inventory (after a reload or a new start of Home Assistant) takes of
        the refused paths and of the paths outside the positive list only
        those the plant has an entity for: the app's description of any other
        path (kept after a cloud change) gave it a resource and derived rows
        the live view never makes (the calculated supply overshoot). Such an
        entity keeps its object (P10), unavailable: its path is never asked
        (a refused one once a day, ``_requery_refused``), its stored
        description is no find, and no new calculated sensor comes from it
        (``withholds``)."""
        refused = self._refused()
        offers = self.view_capabilities.gateway.offers
        registered = set(
            registered_paths(
                self.hass,
                self._config_entry.entry_id,
                self.gateway.gateway_id,
                resources,
            )
        )
        super().start_from_inventory(
            self._hold_for_names(
                {
                    path: resource
                    for path, resource in resources.items()
                    if path in registered or (offers(path) and path not in refused)
                }
            ),
            **options,
        )

    def _opted_in_shown(self, stored: Mapping[str, Resource]) -> dict[str, Resource]:
        """R-39: the inventory keeps no value of an opt-in diagnostic. Where
        the stored descriptions stand for a discovery, the value an enabled
        entity of one shows stays (otherwise every start would wipe it until
        its next reading)."""
        shown = getattr(self, "data", None) or {}
        return {
            path: snapshot.resource
            for path, resource in stored.items()
            if not resource.has_value
            and is_opt_in_diagnostic_resource(path)
            and (snapshot := shown.get(path)) is not None
            and snapshot.resource.has_value
        }

    def _discovery_answered(self, resources: Mapping[str, Resource]) -> None:
        """OA-LL-N2: a block of the running discovery answered now; the
        first answer of each path counts as its reading at that time."""
        now = _plant_clock.monotonic()
        for path in resources:
            self._answered_at.setdefault(path, now)
        self._cloud_answered.update(resources)
        self._found_now = self._found_now or bool(resources)

    async def _async_discover_data(self, **options: Any) -> Any:
        """OA-LL-N2: the readings of a discovery count with the time of their
        answer, not with its end: each group is next due at the latest one
        interval after the first answer of one of its paths (a long
        discovery moved the first plan reading of the main readings up to
        1455 s after their answer, above 1.1 main intervals)."""
        self._answered_at = {}
        data = await super()._async_discover_data(**options)
        now = dt_util.utcnow()
        for path in (self._doubtful.keys() - self._cloud_answered) & data.keys():
            data[path] = self._held_in_doubt(data[path], self._doubtful[path], now)
        self._deadlines_from_answers()
        return data

    def _held_in_doubt(
        self, snapshot: ResourceSnapshot, since: datetime, now: datetime
    ) -> ResourceSnapshot:
        """0f Nr. 27, 31 (X150, RV-OA-LL round 17): a path the discovery left
        in doubt (a wave) is no find. Like a value held in a wave it keeps the
        value it showed, the one carried over from the view before (K-4) or
        else its stored description, for one validity from the beginning of
        the doubt (a cloud change in a wave has no gap); after that, like one
        of a start from the inventory, it shows no value until its own
        reading answers; so does one without a value to hold (as a reading
        in a wave, ``_wave_held``). A refusal of its own reading refuses
        it."""
        carried = self._carried.get(snapshot.resource.path)
        held = replace(
            snapshot,
            resource=snapshot.resource if carried is None else carried.resource,
            last_success=since,
            last_attempt=since,
        )
        if _shows_value(held.resource) and not self._expired(held, now):
            return held
        return _unread(snapshot)

    async def _async_read_fault_candidates(
        self, snapshots: dict[str, ResourceSnapshot]
    ) -> None:
        """INV-36: the later read of the fault sources (/notifications) is
        one of the settings, also in the levels low and critical."""
        with request_purpose(Purpose.POLL_SETTINGS):
            await super()._async_read_fault_candidates(snapshots)

    async def _async_recover_manual_setpoint(
        self, mode_path: str, setpoint_path: str
    ) -> None:
        """INV-36: the search for a setpoint after a change of the mode (P93)
        asks again, as a reading of the settings, for what the other mode
        refused (``SETPOINT_SEARCH``)."""
        with request_purpose(SETPOINT_SEARCH):
            await super()._async_recover_manual_setpoint(mode_path, setpoint_path)

    def _deadlines_from_answers(self) -> None:
        """The deadline of each group: at the latest one interval of the
        group after the first discovery answer of one of its paths."""
        for group, paths in self._paths_by_group.items():
            times = [
                self._answered_at[path] for path in paths if path in self._answered_at
            ]
            if times and group in self._next_update:
                self._next_update[group] = min(
                    self._next_update[group],
                    min(times) + self._group_interval(group).total_seconds(),
                )

    def _plan_after_discovery(
        self, resources: Mapping[str, Resource], shape: PlantShape | None
    ) -> None:
        """RV-OA-5b K4: after a complete discovery that found paths, the plan
        is computed again with the real paths per group (and circuits),
        counted as the source counts them; a different count is followed by
        a new start of the source after this cycle (RV-OA-5a W5), once per
        source. X150 (RV-OA-LL round 18 F-2): this holds for every complete
        run that found paths, also for a run of the search of missing parts
        that asks the parts a wave left open; a run without a find (the start
        of the new source, a part still refused) counts nothing (its counts
        stand on another stock than the source's: no new start after new
        start)."""
        if self._rebuild_reason is not None:
            return
        counts = self._owa_source.plan_counts(self.gateway, resources)
        built = shape if self._built_counts and shape is not None else ASSUMED_SHAPE
        if needs_rebuild(built, shape, built_counts=self._built_counts, counts=counts):
            self._rebuild_reason = REBUILD_DISCOVERY

    async def _async_update_data(self) -> Any:
        if self._look_now():
            # K-1: the new source starts at once; its start reads take the
            # place of this cycle (no main reading twice).
            return self.data
        before = dict(self.data or {})
        # RV-OA-LL round 14 (H-1): finds of a cycle that ended with an error
        # are no answer of the next one; finds of this cycle set it again.
        self._found_now = False
        self._hold_refused()
        data = await super()._async_update_data()
        self._hold_unoffered()
        self._note_refused(before, data)
        self._follow_plan()
        return data

    def refuses(self, path: str) -> bool:
        """Whether the Open Web API refused this path of the app's
        description (REFUSED): it delivers it no more than a path outside
        its positive list (the guards of a write, ON-2-T3)."""
        return path in self._refused()

    def _refused(self) -> set[str]:
        """The paths of the app's descriptions the Open Web API refused; the
        first source after a new start of Home Assistant takes them from the
        inventory (RV-OA-LL round 12, 0f Nr. 33)."""
        known = self.hass.data.setdefault(REFUSED, {})
        refused = known.setdefault(self.gateway.gateway_id, set())
        if not self._refused_loaded and self.inventory is not None:
            # Once per source; the inventories of several entries add up.
            self._refused_loaded = True
            refused.update(self.inventory.refused(self.gateway.gateway_id))
        return refused

    def withholds(self, path: str) -> bool:
        """Whether this source withholds the reading of a path: refused, or
        outside its positive list. Such a stored path stays only for the
        object of its entity (P10); no new calculated sensor comes from it
        (``derived_sensors._all_candidates``, P10a)."""
        return path in self._refused() or not self.view_capabilities.gateway.offers(
            path
        )

    def _note_refused(self, before: Mapping[str, Any], data: Any) -> None:
        """OA-ON-2-S03: a path of the app's description that this source had
        not read yet and the Open Web API refused (403/404/406; the gateway's
        energy collections after a change from the app) is not read again
        until a discovery of the Open Web API finds it (_hold_refused), also
        after a new start of the source, and its stored description does not
        stand for a discovery (it would show the app's old values as a fresh
        reading, P12). The energy shows in the series of the recordings.
        RV-OA-LL round 12: a refusal counts only in a cycle in which another
        reading answered (many refusals at once with no answer are a
        disturbance, not a day-long refusal: those paths wait for a cycle
        with answers, ``_doubtful``); it is kept with its time over a new
        start of Home Assistant. Round 13: "answered" and "not read yet" go
        by the answers of the Open Web API in this source, not by the snapshot
        being available: a path the discovery leaves as found by its stored
        description (in OL a paired reading the local access gives, which the
        start reads skip) is refused by the first refusal of its own reading
        (0f Nr. 31, 33); one the Open Web API answered before fails as a known
        reading."""
        if not isinstance(data, Mapping) or self.inventory is None:
            return
        gateway_id = self.gateway.gateway_id
        candidates = []
        answered, self._found_now = self._found_now, False
        for path, snapshot in data.items():
            old = before.get(path)
            read_now = old is None or snapshot.last_attempt != old.last_attempt
            if snapshot.available and read_now:
                if snapshot.source not in _NO_CLOUD_ANSWER:
                    answered = True
                    self._cloud_answered.add(path)
                    # The doubt ends with an answer of its own reading (not
                    # with a value held in it, _held_in_doubt).
                    self._doubtful.pop(path, None)
            elif (
                old is not None
                and (
                    old.last_error_category == "startup_inventory"
                    or (read_now and path not in self._cloud_answered)
                )
                and snapshot.last_error_category in _REFUSALS
                and self.inventory.origin(gateway_id, path) is None
            ):
                candidates.append(path)
        if answered:
            self._refuse(candidates)
        else:
            self._doubt(candidates)
        self._judge_requeried()
        self._hold_refused()

    def _judge_requeried(self) -> None:
        """0f Nr. 33: a refused path asked again that answers now is no
        longer refused (its entity shows the value without a new start); a
        refusal (403, 404) refuses it again: it waits another day
        (``REFUSAL_RETRY``). A path not asked yet (the gate held its group
        back) or without an answer about the reading stays asked for."""
        if self.inventory is None or not self._requeried:
            return
        gateway_id = self.gateway.gateway_id
        refused = self._refused()
        again = []
        for path, attempts in tuple(self._requeried.items()):
            metrics = self._capability_metrics.get(path)
            if metrics is None or metrics.attempts <= attempts:
                continue
            if metrics.last_result == "success":
                refused.discard(path)
                self.inventory.release_refused(gateway_id, (path,))
                self._requery_added.discard(path)
            elif metrics.last_result in _REFUSED_RESULTS:
                again.append(path)
            else:
                # No answer about the reading (a timeout, a wave of 404):
                # asked again after the pause of that failure.
                self._requeried[path] = metrics.attempts
                continue
            del self._requeried[path]
        self.inventory.note_refused(gateway_id, again)
        # A path without an entity leaves the resources again (no object).
        if dropped := self._requery_added.intersection(again):
            self._requery_added -= dropped
            for path in dropped:
                self.resources.pop(path, None)
                if isinstance(self.data, dict):
                    self.data.pop(path, None)
            self._rebuild_poll_groups()

    def _hold_refused(self) -> None:
        """The refused paths wait like a reading refused before (the pause of
        a 404); a new start of the source keeps them waiting. Those asked
        again (``_requery_refused``) do not."""
        now = _plant_clock.monotonic()
        asked = self._requery_refused()
        for path in (self._refused() & set(self.resources)) - asked:
            if self._negative_until.get(path, 0.0) <= now:
                pause = self._refusal_pause(path, 404).total_seconds()
                self._negative_until[path] = now + pause

    def _requery_refused(self) -> set[str]:
        """0f Nr. 33 (RV-OA-LL round 12): a refused path of the positive list
        is asked once more ``REFUSAL_RETRY`` after its last refusal, with
        the readings of its group, in the gate and the budget of every
        reading (its pause ends). A path without a resource (no entity, or
        left out by a discovery) joins the resources for that reading. A
        path no cycle reads (a container) is asked by the discovery only.
        The paths asked until their answer (``_judge_requeried``)."""
        if self.inventory is None:
            return set()
        gateway_id = self.gateway.gateway_id
        refused = self._refused()
        self._requeried = {  # a discovery found one meanwhile
            path: attempts
            for path, attempts in self._requeried.items()
            if path in refused
        }
        noted = self.inventory.refused(gateway_id)
        offered = self.offered_path
        now = dt_util.utcnow()
        stored: dict[str, Resource] | None = None
        added = False
        for path in sorted(refused):
            at = noted.get(path)
            if path not in self._requeried and (
                at is None
                or now - at < REFUSAL_RETRY
                or (offered is not None and not offered(path))
            ):
                continue
            if path not in self.resources:
                if stored is None:
                    stored = self.inventory.resources(gateway_id)
                if (
                    path not in stored
                    or self._poll_group(stored[path]) not in self._poll_intervals
                ):
                    continue
                self.resources[path] = stored[path]
                self._requery_added.add(path)
                added = True
            elif self._poll_group(self.resources[path]) not in self._poll_intervals:
                continue
            if path not in self._requeried:
                metrics = self._capability_metrics.get(path)
                self._requeried[path] = 0 if metrics is None else metrics.attempts
                self._negative_until.pop(path, None)
        if added:
            self._rebuild_poll_groups()
        return set(self._requeried)

    def _early_reads(
        self,
        paths_by_group: Mapping[PollGroup, tuple[str, ...]],
        due_groups: tuple[PollGroup, ...],
        now_monotonic: float,
    ) -> tuple[tuple[PollGroup, str], ...]:
        """RV-OA-LL round 6 W-1: the paths of a slot (O41) only in a cycle
        that reads a due group anyway; a slot whose time came waits for the
        next such cycle. A refresh outside the wake-ups (the read-back of a
        change, an explicit refresh) moves the wake-ups of Home Assistant,
        not the deadlines of the groups: a slot read alone a wake-up before
        the main readings then cost a request of its own in every main
        interval (the day of the border plant at 605 instead of 532
        requests after a new start of the source 9 s later)."""
        if not any(
            set(paths_by_group.get(group, ())) - self._progress(group, now_monotonic)
            for group in due_groups
        ):
            return ()
        return super()._early_reads(paths_by_group, due_groups, now_monotonic)

    def _advance_groups(
        self, groups: tuple[PollGroup, ...], now_monotonic: float
    ) -> None:
        """RV-OA-LL round 6 W-1: the next deadline of a group read now is
        the deadline it had, moved on by whole intervals of the group to the
        first one more than half an interval after this reading. Each group
        keeps its grid: a reading a wake-up late, a refresh outside the
        wake-ups or a new start of the source that took longer moves no
        deadline against another, groups due together stay together, so the
        requests of a day do not depend on the phase of the wake-ups. A
        group read late keeps its next deadline (no interval is skipped)."""
        previous = {group: self._next_update.get(group) for group in groups}
        super()._advance_groups(groups, now_monotonic)
        for group, deadline in previous.items():
            if deadline is None:
                continue
            interval = self._group_interval(group).total_seconds()
            steps = math.floor((now_monotonic + interval / 2 - deadline) / interval)
            self._next_update[group] = deadline + max(0, steps + 1) * interval

    def _look_now(self, now: float | None = None) -> bool:
        """W-1, RV-OA-5a-N4 K-1: the first look of a plan built before the
        local inventory came: one main interval after it came, at the next
        deadline of the main readings and before the cycle reads them. With
        other paired readings than built the new source starts at once and
        True is returned: the cycle reads nothing, the start reads of the new
        source take its place, so the look costs no main reading twice (a new
        source has no values and reads every group at its start). K-5: only
        after a cycle that succeeded, else at a later deadline."""
        now = _plant_clock.monotonic() if now is None else now
        if not self._local_pending or self._local_known_since is None:
            return False
        if not self.last_update_success:
            # K-5: not in an outage of the cloud (the cycle would show the
            # plant as available until the new start); the next deadline.
            return False
        if not self._owa_source.local_published():
            self._local_known_since = None
            return False
        main = self._plan.intervals[PollGroup.FAST].total_seconds()
        if now - self._local_known_since < LOCAL_FIRST_INTERVALS * main:
            return False
        due = self._next_update.get(PollGroup.FAST, 0.0)
        if now + POLL_DUE_TOLERANCE_SECONDS < due:
            return False
        self._local_pending = False
        self._owa_source.local_looked()
        if self._rebuild_asked or (
            self._owa_source.local_skipped(self.gateway) == self._built_skipped
        ):
            return False
        self._rebuild_asked = self._owa_source.rebuild_read_plan(REBUILD_LOCAL_READINGS)
        return self._rebuild_asked and self.data is not None

    def _follow_plan(self, now: float | None = None) -> str | None:
        """RV-OA-5a W5: after a cycle, whether the plan is computed anew (the
        first complete discovery found other paths, or q of the gateway has
        differed from the plan's for 24 h; B2: the local access has given
        other paired readings by its inventory for 24 h); the source starts
        anew once. W-1: for a plan built before the local inventory came it
        notes since when the inventory is there; the look itself comes
        before a cycle (``_look_now``)."""
        # The clock of the plant coordinator (the harness steps it).
        now = _plant_clock.monotonic() if now is None else now
        reason = self._rebuild_reason
        quota = self._owa_source.connection.quota(self.gateway.gateway_id)
        if quota == self._plan_quota:
            self._quota_since = None
        elif self._quota_since is None:
            self._quota_since = now
        elif now - self._quota_since >= QUOTA_REBUILD_SECONDS:
            reason = reason or REBUILD_QUOTA
        if self._local_pending:
            if not self._owa_source.local_published():
                self._local_known_since = None
            elif self._local_known_since is None:
                self._local_known_since = now
        else:
            skipped = self._owa_source.local_skipped(self.gateway)
            if skipped != self._built_skipped:
                self._local_equal_since = None
                if self._local_since is None:
                    self._local_since = now
                elif now - self._local_since >= LOCAL_REBUILD_SECONDS:
                    reason = reason or REBUILD_LOCAL_READINGS
            elif self._local_since is not None:
                # K-6: the difference ends once the readings have equalled
                # the plan's for LOCAL_EQUAL_SECONDS.
                if self._local_equal_since is None:
                    self._local_equal_since = now
                elif now - self._local_equal_since >= LOCAL_EQUAL_SECONDS:
                    self._local_since = self._local_equal_since = None
        if reason is None or self._rebuild_asked:
            return None
        self._rebuild_asked = self._owa_source.rebuild_read_plan(reason)
        return reason if self._rebuild_asked else None

    def _hold_unoffered(self, now: float | None = None) -> tuple[str, ...]:
        """INV-34, once a day: the stored descriptions of paths the Open Web
        API does not offer do not age while the plant has their entities."""
        now = time.time() if now is None else now
        offered = self.offered_path
        if (
            self.inventory is None
            or offered is None
            or (self._held_at is not None and now - self._held_at < HOLD_SECONDS)
        ):
            return ()
        self._held_at = now
        gateway_id = self.gateway.gateway_id
        return self.inventory.hold_unoffered(
            gateway_id,
            registered_paths(
                self.hass,
                self._config_entry.entry_id,
                gateway_id,
                self.inventory.resources(gateway_id),
            ),
            offered,
        )


def registered_paths(
    hass: HomeAssistant,
    entry_id: str,
    gateway_id: str,
    stored: Iterable[str],
    *,
    enabled: bool = False,
) -> tuple[str, ...]:
    """The stored paths the plant has a registered entity for (RV-OA-5a-2
    W2). A unique ID is ``<gateway>:<key>`` and its key starts with the
    key of the path (entity_keys.semantic_key): a reading ``a:b:c``, a part
    of a value ``a:b:c:<subkey>``, a control ``a:b:c:control``; a reading
    under its usual name (canonical_supply_path) or its legacy key counts
    for the path it reads. ``enabled``: only entities not disabled."""
    prefix = f"{gateway_id}:"
    keys: set[str] = set()
    for entity in er.async_entries_for_config_entry(er.async_get(hass), entry_id):
        if enabled and entity.disabled_by is not None:
            continue
        if entity.unique_id.startswith(prefix):
            parts = entity.unique_id.removeprefix(prefix).split(":")
            keys.update(":".join(parts[:end]) for end in range(1, len(parts) + 1))
    return tuple(path for path in stored if not keys.isdisjoint(_path_keys(path)))


def _unread(snapshot: ResourceSnapshot) -> ResourceSnapshot:
    """P12: a stored description that is no find: like one of a start from
    the inventory it shows no value until its own reading answers."""
    return replace(
        snapshot,
        available=False,
        freshness=Freshness.STALE,
        last_error_category="startup_inventory",
        ended=True,
    )


def _shows_value(resource: Resource) -> bool:
    """Whether a resource has a value to hold in a wave: one value, or a
    list of values (the energy collections, the heat demand)."""
    return holds_value(resource) or bool(resource.has_values and resource.values)


def _path_keys(path: str) -> set[str]:
    """The keys an entity of the path can start its unique ID with, and the
    keys of the calculated sensors made from it (RV-OA-LL round 12 P3, round
    18: as the modules of the calculated sensors name them, ``made_from``):
    a registered one keeps the path over a start from the inventory like an
    entity of the path itself."""
    return {
        semantic_key(path, None),
        semantic_key(canonical_supply_path(path), None),
        *(
            f"gateway:{key}"
            for (legacy, _part), key in LEGACY_KEYS.items()
            if legacy == path
        ),
        *(
            f"{semantic_key(match[1], None)}:{name}"
            for pattern, name in made_from()
            if (match := pattern.fullmatch(path)) is not None
        ),
    }


def gate_allowed(catalogs: dict[GatewayKind, WebCatalog]) -> Callable[[str, str], bool]:
    """The positive list of every pinned variant (the client's own check)."""

    def allowed(method: str, path: str) -> bool:
        return any(catalog.allows(method, path) for catalog in catalogs.values())

    return allowed
