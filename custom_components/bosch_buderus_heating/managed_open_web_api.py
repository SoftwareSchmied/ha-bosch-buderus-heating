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
from collections.abc import Callable
from datetime import date
from typing import TYPE_CHECKING, Any, Final

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.loader import async_get_integration
from homeassistant.util.hass_dict import HassKey

from .access_types import ACCESS_TYPES
from .cloud_http import SecretValue
from .cloud_pauses import cloud_pause_store
from .configuration import (
    STORAGE_VERSION,
    ConfigurationError,
    StoredBinding,
    StoredConnection,
    load_configuration,
)
from .configuration_management import section
from .connection_runtime import ConnectionPhase, SourceDriver, SourceFailure
from .const import DOMAIN
from .open_web_api._spec_catalog import (
    K30_WEB,
    K40_WEB,
    WebCatalog,
    async_load_web_catalog,
)
from .open_web_api.client import GatewayKind, OpenWebApiClient, user_agent
from .open_web_api.phases import Phase
from .open_web_api.policy import open_web_api_policy
from .open_web_api.provider import SNAPSHOT_VERSION as PROVIDER_SNAPSHOT_VERSION
from .open_web_api.provider import OpenWebApiProvider
from .pointt.exceptions import SourceStopped
from .request_gate import LEVELS, QuotaPolicy, RequestGate
from .request_gate_store import GateBinding, gate_store

if TYPE_CHECKING:
    from .connection_runtime import ConnectionRuntime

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
    return open_web_api_policy(gate_allowed(catalogs), puts)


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
        self._closed = False
        # The permission the listeners of the runtime saw last.
        self._shown_permission: str | None = "unknown"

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
        self.gate = gate
        entry_id, store = self.entry.entry_id, gate_store(self.hass)
        if (binding := self.hass.data.get(GATE_BINDING)) is not None:
            # The row of this access for the access pause (cloud_pauses).
            binding.add_access(entry_id, self.connection_id)
        permission = store.permission(entry_id, self.connection_id, self._epoch)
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
            },
            on_change=self._permission_changed,
            on_state=self._provider_changed,
        )

    def source(self, binding_id: str, binding: StoredBinding) -> SourceDriver:
        """The runtime source of a binding (the neutral cloud source with the
        coordinator of the Open Web API) follows with OA-5a; until then a
        binding of this kind does not start."""
        raise SourceFailure(ConnectionPhase.UNSUPPORTED)

    def startup_finished(self, binding_id: str) -> None:
        """The start of a binding's source is over (``SourceConnection``)."""

    async def gateways(self) -> tuple[Any, ...]:
        """The gateways of the key (kept for an hour, shared by the sources)."""
        return await self._provider().list_gateways()

    async def close(self) -> None:
        self._closed = True
        if self._confirm is not None:
            self._confirm.cancel()
            self._confirm = None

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
        if provider.permission != self._shown_permission:
            # Capabilities and reasons follow the permission at once, without
            # writing the entry (OA-U-23).
            self._shown_permission = provider.permission
            self.runtime.view_changed()
        self._schedule_confirmation()

    def _schedule_confirmation(self) -> None:
        """A held 401 is confirmed by a timer once it is due."""
        provider = self.provider
        due = None if provider is None else provider.confirmation_in()
        if self._confirm is not None:
            self._confirm.cancel()
            self._confirm = None
        if due is None or self._closed:
            return

        def confirm() -> None:
            self._confirm = None
            if provider is not None and not self._closed:
                self.hass.async_create_background_task(
                    provider.async_confirm_key(),
                    "home_comfort_open_web_api_confirm",
                    eager_start=False,
                )

        self._confirm = self.hass.loop.call_later(due + 0.1, confirm)


def gate_allowed(catalogs: dict[GatewayKind, WebCatalog]) -> Callable[[str, str], bool]:
    """The positive list of every pinned variant (the client's own check)."""

    def allowed(method: str, path: str) -> bool:
        return any(catalog.allows(method, path) for catalog in catalogs.values())

    return allowed
