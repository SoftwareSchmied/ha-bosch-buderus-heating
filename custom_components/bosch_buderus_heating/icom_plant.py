"""A system with an iCom gateway and no cloud, read in full locally (P16b, beta).

An iCom gateway offers the same resource tree as the cloud passes on to it.
A system set up without a cloud (or whose cloud access was removed or, X152,
switched off) is therefore run by the normal discovery and polling of a cloud
system, only that every read goes to the gateway through its local access:
the same devices, entities and unique IDs as with the cloud, so adding the
cloud later duplicates nothing. A cloud access switched on again takes the
system over without a gap: this view keeps reading until the cloud publishes.

* ``IcomTreeClient`` is the part of the PointT client the coordinator uses,
  answered by the running local access (``IcomSource.tree_read``): one
  request at a time with the access's gap, its pauses and its stop. It never
  sends anything to the cloud; what only the cloud offers (recordings, the
  firmware update list, tariff hours) is answered as not offered.
* It never writes: a control of the system takes the local write way of the
  access (P16.2). Like its readings, its changes go only through the local
  access (P16c); there is no other way to take them over.
* The polling uses the cloud-friendly profile (the fastest group every two
  minutes), the same rates as the cloud reads an iCom gateway with.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Sequence
from dataclasses import replace
from typing import TYPE_CHECKING, Any, Final, cast

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from . import icom_source
from .capabilities import GATEWAY_TREE_VIEW
from .const import PollingProfile
from .icom_client import IcomError, IcomProblem, IcomReply
from .icom_profile import is_icom_gateway
from .icom_write import LocalWriteUnavailable, icom_binding
from .local_state import LocalCondition
from .managed_local_plant import TargetHost
from .managed_pointt import ManagedPointTCoordinator
from .pointt import Gateway, PointTClient
from .pointt.bulk import normalize_resource_path
from .pointt.const import MAX_BULK_PATHS
from .pointt.exceptions import (
    InvalidPayload,
    PointTError,
    RequestTimeout,
    ResourceForbidden,
    ResourceNotFound,
    ServiceUnavailable,
    UnexpectedHttpStatus,
)
from .pointt.models import BatchItemResult, JsonValue, Resource
from .pointt.parsers import parse_resource
from .pointt.transport import between_requests

if TYPE_CHECKING:
    from .connection_runtime import ConnectionRuntime
    from .icom_source import IcomSource
    from .managed_pointt import PointTSource

_LOGGER = logging.getLogger(__name__)

# A first discovery waits for the access to recognise its gateway; then it is
# tried again after this many seconds while nothing was found.
START_RETRY: Final = 30.0
_NOT_WRITTEN: Final = "The local system view does not write this way"


def icom_plant_target(runtime: object, target_id: str) -> bool:
    """Whether a system without a cloud is read in full from its iCom gateway."""
    return icom_source.LOCAL_PLANT_TREE and icom_binding(runtime, target_id) is not None


def _source(runtime: object, target_id: str) -> IcomSource | None:
    found = icom_binding(runtime, target_id)
    if found is None:
        return None
    binding_id, connection_id = found
    driver = getattr(runtime, "connection_driver", lambda _key: None)(connection_id)
    sources = getattr(driver, "sources", None)
    source = sources.get(binding_id) if isinstance(sources, dict) else None
    return cast("IcomSource | None", source)


def _read_error(path: str, error: IcomError) -> PointTError:
    """The PointT error of a failed local read (never a text of the answer)."""
    problem, status = error.problem, error.status
    if problem is IcomProblem.NOT_FOUND:
        return ResourceNotFound(path, status or 404)
    if problem is IcomProblem.FORBIDDEN:
        return ResourceForbidden(path, status or 403)
    if problem is IcomProblem.TIMEOUT:
        return RequestTimeout(request_sent=True)
    if problem in (IcomProblem.EMPTY, IcomProblem.UNUSABLE) or (
        problem is IcomProblem.UNDECRYPTABLE and path in icom_source.UNDECRYPTABLE_PATHS
    ):
        # An answer no gateway decrypts for this path is its fault alone.
        return InvalidPayload("The gateway's answer is no resource")
    if problem is IcomProblem.HTTP_ERROR and status is not None:
        return UnexpectedHttpStatus(status)
    # No connection, an overload answer, an answer that is not the gateway's.
    return ServiceUnavailable(status if problem is IcomProblem.BUSY else None)


class IcomTreeClient(PointTClient):
    """The coordinator's client of a system without a cloud: the gateway.

    Reads go to the running local access of the target; nothing is ever sent
    to the cloud, and nothing is written here.
    """

    def __init__(
        self, hass: HomeAssistant, runtime: object, target_id: str, gateway_id: str
    ) -> None:
        from .managed_cloud import _DormantTokens

        super().__init__(
            async_get_clientsession(hass), _DormantTokens(), gateway_id=gateway_id
        )
        self._runtime, self._target_id = runtime, target_id
        # The paths the gateway answered with a reading, and whether its last
        # answers refused every reading (see the bulk read).
        self._answered: set[str] = set()
        self._refusing = False

    @property
    def requests_sent(self) -> int | None:
        """X120: the reads go to the gateway and are not counted here."""
        return None

    def source(self) -> IcomSource | None:
        """The running local access of the target, looked up per read."""
        return _source(self._runtime, self._target_id)

    async def _read(self, path: str) -> IcomReply:
        source = self.source()
        if source is None:
            raise icom_source.IcomTreeUnavailable
        reply: IcomReply = await source.tree_read(path)
        return reply

    async def get_resource(
        self,
        gateway_id: str,
        path: str,
        *,
        fallback_reason: str | None = None,
    ) -> Resource:
        self._encode_gateway(gateway_id)
        normalized = normalize_resource_path(path)
        try:
            reply = await self._read(normalized)
        except icom_source.IcomTreeUnavailable:
            raise ServiceUnavailable(request_sent=False) from None
        except IcomError as error:
            if (
                self._refusing
                and normalized in self._answered
                and error.problem in (IcomProblem.NOT_FOUND, IcomProblem.FORBIDDEN)
            ):
                # The gateway still refuses everything (see the bulk read).
                raise ServiceUnavailable(request_sent=True) from None
            raise _read_error(normalized, error) from None
        resource = parse_resource(reply.document, path=normalized)
        self._answered.add(normalized)
        self._refusing = False
        return resource

    async def get_resources_bulk(
        self,
        gateway_id: str,
        paths: Sequence[str],
        *,
        chunk_size: int = MAX_BULK_PATHS,
        retryable: bool = True,
        request_type: str | None = None,
    ) -> tuple[BatchItemResult, ...]:
        """One read after the other; a path the gateway does not offer ends
        alone. Without any answer of the gateway the whole request failed.

        A request in which every reading is refused (401, 403, 404), among
        them one the gateway answered before, failed as a whole as well: the
        device at the address refuses everything (another device got the
        address, or the gateway refuses for a while), which says nothing
        about a single reading. No reading is paused for a day then; the
        readings come back with the first normal answer.

        Within a polling cycle a waiting change goes first between two reads
        (each takes a second or more on the gateway), not only between two
        blocks."""
        self._encode_gateway(gateway_id)
        results: list[BatchItemResult] = []
        answered = False
        known_refused = False
        gone: PointTError | None = None
        first: PointTError | None = None
        for index, raw in enumerate(paths):
            path = normalize_resource_path(raw)
            if gone is not None:
                # The access stopped or paused: no further request.
                results.append(BatchItemResult(gateway_id, path, None, error=gone))
                continue
            if index:
                await between_requests()
            try:
                reply = await self._read(path)
            except icom_source.IcomTreeUnavailable:
                gone = ServiceUnavailable(request_sent=False)
                first = first or gone
                results.append(BatchItemResult(gateway_id, path, None, error=gone))
                continue
            except IcomError as error:
                failure = _read_error(path, error)
                if error.problem in (IcomProblem.NOT_FOUND, IcomProblem.FORBIDDEN):
                    answered = True
                    known_refused = known_refused or path in self._answered
                    status: int | None = failure.status  # type: ignore[attr-defined]
                else:
                    # Never read again at once: the next cycle asks again.
                    status = None
                    first = first or failure
                results.append(BatchItemResult(gateway_id, path, status, error=failure))
                continue
            answered = True
            try:
                resource = parse_resource(reply.document, path=path)
            except PointTError as error:
                results.append(BatchItemResult(gateway_id, path, None, error=error))
                continue
            self._answered.add(path)
            self._refusing = False
            results.append(BatchItemResult(gateway_id, path, 200, resource))
        if not answered and first is not None:
            raise first
        if known_refused and all(
            isinstance(item.error, (ResourceForbidden, ResourceNotFound))
            for item in results
        ):
            self._refusing = True
            raise ServiceUnavailable(request_sent=True)
        return tuple(results)

    async def _request_with_sequence(
        self, method: str, path: str, **kwargs: Any
    ) -> tuple[JsonValue, int]:
        """Never a cloud request: what only the cloud offers is not offered."""
        if method == "GET":
            raise ResourceNotFound(kwargs.get("resource_path") or "/", 404)
        raise LocalWriteUnavailable(_NOT_WRITTEN)

    async def put_resource_value(
        self, gateway_id: str, path: str, value: JsonValue
    ) -> Resource | None:
        raise LocalWriteUnavailable(_NOT_WRITTEN)


class _CloudFriendly:
    def polling_profile(self) -> PollingProfile:
        return PollingProfile.CLOUD_FRIENDLY


class IcomPlantHost(TargetHost):
    """What the coordinator needs of a source, for a system without a cloud.

    Current until the view ends; never signs in and never requests from the
    cloud.
    """

    def __init__(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry[Any],
        runtime: ConnectionRuntime,
        target_id: str,
        gateway_id: str,
    ) -> None:
        super().__init__(hass, entry, runtime, target_id, gateway_id)
        self.connection.configuration = _CloudFriendly()
        self.runtime = runtime
        self._closed = False

    def current(self) -> bool:
        return not self._closed

    def ensure_current(self) -> None:
        if self._closed:
            from .pointt.exceptions import SourceStopped

            raise SourceStopped()

    def publish_partial(self, coordinator: object) -> None:
        """New entities may be there: the platforms look again."""
        if not self._closed:
            self.runtime.view_changed()

    def close(self) -> None:
        self._closed = True


class IcomPlantCoordinator(ManagedPointTCoordinator):
    """The coordinator of a system without a cloud, reading its gateway."""

    # Read in full through the gateway's local access, without a cloud
    # account (P16b): reported in the diagnostics like a gateway of a binding;
    # control.cloud_down_error names the local access instead of the cloud.
    view_capabilities = GATEWAY_TREE_VIEW

    def __init__(
        self,
        host: IcomPlantHost,
        client: IcomTreeClient,
        gateway: Gateway,
        *,
        for_switched_off_cloud: bool = False,
    ) -> None:
        super().__init__(cast("PointTSource", host), client, gateway)
        self._host = host
        # X152: built for a system whose cloud access is switched off (not
        # removed): kept for that cloud switched on again until it publishes.
        self.view_capabilities = replace(
            GATEWAY_TREE_VIEW, switched_off_cloud=for_switched_off_cloud
        )
        # The readings are the gateway's own: no pairing with a cloud reading,
        # no entity per source.
        self.local_selection = None
        # P16c: the changes follow the readings, through the local access.
        self.local_control = True
        self.offers_controls = True
        self._start_task: asyncio.Task[None] | None = None
        self._access_changed = asyncio.Event()
        self._ended = False

    # ----------------------------------------------------------- lifecycle

    async def async_stop_source(self, *, retain: bool = False) -> None:
        """``retain``: the runtime keeps this view, which starts reading now."""
        if retain and not self._ended:
            if self._start_task is None:
                self._start_task = self.hass.async_create_background_task(
                    self._async_start(), "home_comfort_icom_plant", eager_start=False
                )
            return
        if self._ended:
            return
        self._ended = True
        self._host.close()
        task, self._start_task = self._start_task, None
        if task is not None and not task.done():
            task.cancel()
        await super().async_stop_source()

    async def async_release_retention(self) -> None:
        """The view ends (a cloud added, the local access removed, unload)."""
        await self.async_stop_source()

    def retain_for_local(self) -> bool:
        """X152: a view of a system whose cloud access was switched off is
        kept for that cloud switched on again, reading on until it publishes
        (the same entities without a gap). Never kept for a cloud added
        later, which starts anew."""
        if self._ended or not self.for_switched_off_cloud:
            return False
        allowed = getattr(self._host.runtime, "tree_handover_allowed", None)
        return callable(allowed) and allowed(self._host.binding.target_id) is True

    @property
    def cloud_switched_off(self) -> bool:
        """X152: the system has a cloud access, only switched off now (the
        actions only the cloud carries out say so)."""
        state = getattr(self._host.runtime, "cloud_state", None)
        return callable(state) and state(self._host.binding.target_id) == "off"

    @callback
    def hold_without_cloud(self) -> None:
        """The view reads the gateway's fault list itself, with or without a
        cloud: nothing changes when a cloud access is switched off."""

    async def async_hand_over_faults(self, owner: object | None = None) -> None:
        """X152: the cloud switched on again starts: it loads the baseline
        this view saves now; the view keeps its fault display unchanged until
        that source publishes or gives it back."""
        await self.faults.async_hand_over(owner)

    def rescan_state(self) -> str:
        """X154: a search on request discovers like the cloud's, from the
        gateway; a pause of the local access counts like a cloud pause."""
        source = _source(self._host.runtime, self._host.binding.target_id)
        if source is not None and source.pause_reason is not None:
            return "paused"
        return super().rescan_state()

    def _local_faults_updated(self, selection: Any) -> bool:
        """The coordinator reads the error list itself, as the cloud does."""
        return False

    def outdated(self) -> bool:
        """Nothing the owner chooses changes how this view is built (P16c:
        the controls always take the local access)."""
        return False

    async def _async_start(self) -> None:
        """The first discovery once the access recognised its gateway."""
        while self._host.current():
            if self._ready():
                await self.async_refresh()
                if self.resources:
                    break
            self._access_changed.clear()
            try:
                async with asyncio.timeout(START_RETRY):
                    await self._access_changed.wait()
            except TimeoutError:
                pass
        self._host.publish_partial(self)

    def _ready(self) -> bool:
        source = _source(self._host.runtime, self._host.binding.target_id)
        return source is not None and source.write_ready() is not None

    @callback
    def _local_updated(self) -> None:
        # The access changed (recognised, paused, stopped): try to start.
        self._access_changed.set()

    # ------------------------------------------------------------- the cloud

    def _cloud_auth_required(self) -> bool:
        """The local access waits for new passwords."""
        runtime = self._host.runtime
        found = icom_binding(runtime, self._host.binding.target_id)
        state = runtime.local_state(found[0]) if found is not None else None
        return getattr(state, "condition", None) is LocalCondition.AUTH_REQUIRED

    def _cloud_source_stopped(self) -> bool:
        return not self._host.current()

    async def _async_read_tariff_hours(self, snapshots: Any) -> None:
        """Only the cloud offers the optimised hours."""


async def async_build_icom_plant(
    hass: HomeAssistant,
    entry: ConfigEntry[Any],
    runtime: ConnectionRuntime,
    target_id: str,
    gateway_id: str,
    *,
    for_switched_off_cloud: bool = False,
) -> IcomPlantCoordinator | None:
    """Build the coordinator of a system without a cloud; not started yet.

    None when nothing could read the system (no enabled local access).
    ``for_switched_off_cloud``: its cloud access is switched off (X152).
    """
    from . import _restore_registered_startup_paths
    from .discovery_inventory import discovery_inventory
    from .local_selection import LocalSelection

    if not LocalSelection(runtime, target_id).has_local_access:
        return None
    inventory = discovery_inventory(hass, entry.entry_id)
    await inventory.async_load()
    stored = inventory.gateway(gateway_id)
    gateway = (
        stored.gateway
        if stored is not None and is_icom_gateway(stored.gateway)
        else Gateway(gateway_id, device_type="icom")
    )
    host = IcomPlantHost(hass, entry, runtime, target_id, gateway_id)
    client = IcomTreeClient(hass, runtime, target_id, gateway_id)
    coordinator = IcomPlantCoordinator(
        host, client, gateway, for_switched_off_cloud=for_switched_off_cloud
    )
    _restore_registered_startup_paths(hass, entry, coordinators=(coordinator,))
    coordinator.inventory = inventory
    # A first start shows its entities step by step.
    coordinator.progressive_discovery = not inventory.resources(gateway_id)
    try:
        await coordinator.async_load_fault_state()
    except Exception:
        coordinator.faults.discard()
        await coordinator.async_stop_source()
        raise
    return coordinator
