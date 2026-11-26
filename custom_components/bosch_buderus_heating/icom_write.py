"""Write through the local access of an iCom gateway (P16.2, beta).

Off by default. The owner chooses per iCom access whether a change goes
through the cloud (``off``), through the local access only while the cloud
cannot be used (``cloud_outage``) or always through the local access
(``local_only``). One command never takes both ways: when the local way is
chosen and fails, nothing is sent through the cloud.

The local way uses the same write transaction as the cloud
(``writes.WriteService``): the setting is read from the gateway right before,
checked against its own flags, options and limits, sent once and only
reported as done when a later reading shows the new value. This module only
adapts the gateway's answers to that transaction:

* a write while the access is paused, stopped, waiting for new passwords or
  not confirmed yet is refused at once, without a request;
* the gateway's own settings (``/gateway/...``: passwords, firmware, network,
  clock) are never written locally;
* a refusal of the gateway (HTTP 4xx) is a refusal; a timeout, a lost
  connection or a server error leave the outcome to the read-back.

Expected to work, not yet tested on a real gateway. The counters in the
diagnostics name no value, path, address or ID.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Final

from .configuration import LOCAL_KIND
from .icom_access import is_icom_connection
from .icom_client import IcomClient, IcomError, IcomProblem
from .pointt.exceptions import (
    RequestTimeout,
    ResourceForbidden,
    ResourceNotFound,
    ServiceUnavailable,
    UnexpectedHttpStatus,
    WriteValidationError,
)
from .pointt.models import Resource
from .pointt.parsers import parse_resource

if TYPE_CHECKING:
    from .icom_source import IcomSource

LOCAL_WRITES_KEY: Final = "p16_local_writes"
WRITES_OFF: Final = "off"
WRITES_CLOUD_OUTAGE: Final = "cloud_outage"
WRITES_LOCAL_ONLY: Final = "local_only"
LOCAL_WRITE_MODES: Final = (WRITES_OFF, WRITES_CLOUD_OUTAGE, WRITES_LOCAL_ONLY)
# The gateway's own settings are never written through the local access.
_FORBIDDEN_PREFIX: Final = "/gateway"


class LocalWriteUnavailable(WriteValidationError):
    """The local way was chosen but cannot be used now; nothing was sent."""

    translation_key = "p16_local_write_failed"


def local_write_mode(options: object) -> str:
    """The stored choice of an access; anything unknown counts as off."""
    mode = options.get(LOCAL_WRITES_KEY) if isinstance(options, Mapping) else None
    return mode if isinstance(mode, str) and mode in LOCAL_WRITE_MODES else WRITES_OFF


def writable_locally(path: str) -> bool:
    """Whether a path may ever be written through the local access."""
    return not (path == _FORBIDDEN_PREFIX or path.startswith(_FORBIDDEN_PREFIX + "/"))


@dataclass(slots=True)
class LocalWriteStats:
    """Counts of the local writes for the diagnostics, never a value."""

    mode: str = WRITES_OFF
    sent: int = 0
    confirmed: int = 0
    not_confirmed: int = 0
    refused: int = 0
    unavailable: int = 0
    failed: dict[str, int] = field(default_factory=dict)

    def as_dict(self) -> dict[str, object]:
        return {
            "mode": self.mode,
            "sent": self.sent,
            "confirmed": self.confirmed,
            "not_confirmed": self.not_confirmed,
            "refused": self.refused,
            "unavailable": self.unavailable,
            "failed": dict(sorted(self.failed.items())),
        }


def _error(path: str, error: IcomError) -> Exception:
    """The write transaction's exception for a failed local request."""
    problem, status = error.problem, error.status
    if problem is IcomProblem.TIMEOUT:
        return RequestTimeout(request_sent=True)
    if problem is IcomProblem.BUSY:
        # Never the cloud's rate limit: the outcome is read back.
        return ServiceUnavailable(status)
    if problem is IcomProblem.NOT_FOUND:
        return ResourceNotFound(path, status or 404)
    if problem is IcomProblem.FORBIDDEN:
        return ResourceForbidden(path, status or 403)
    if status is not None and status != 200:
        return UnexpectedHttpStatus(status)
    return ServiceUnavailable(None)


class IcomWriteClient:
    """The part of the PointT client a write transaction uses, on the gateway.

    Bound to one running source; every request goes through its client, so
    the gap and the order of the access hold.
    """

    def __init__(self, source: IcomSource | None, mode: str) -> None:
        self._source = source
        self.mode = mode
        self.stats = source.write_stats if source is not None else LocalWriteStats()
        self.stats.mode = mode

    def _client(self) -> IcomClient:
        source = self._source
        client = source.write_ready() if source is not None else None
        if client is None:
            self.stats.unavailable += 1
            raise LocalWriteUnavailable("The local access cannot write now")
        return client

    async def get_resource(self, gateway_id: str, path: str) -> Resource:
        client = self._client()
        try:
            reply = await client.get(path)
        except IcomError as error:
            raise _error(path, error) from None
        return parse_resource(reply.document, path=path)

    async def put_resource_value(
        self, gateway_id: str, path: str, value: Any
    ) -> Resource | None:
        if not writable_locally(path):
            raise LocalWriteUnavailable("The gateway's own settings stay unchanged")
        client = self._client()
        self.stats.sent += 1
        try:
            await client.write(path, value)
        except IcomError as error:
            converted = _error(path, error)
            if (
                error.status is not None
                and 400 <= error.status < 500
                # P16b.2: an overload answer (429) is no refusal.
                and error.problem is not IcomProblem.BUSY
            ):
                self.stats.refused += 1
            else:
                key = error.problem.value
                self.stats.failed[key] = self.stats.failed.get(key, 0) + 1
            raise converted from None
        return None

    def confirmed(self) -> None:
        self.stats.confirmed += 1

    def not_confirmed(self) -> None:
        self.stats.not_confirmed += 1


def local_write_client(
    runtime: object, target_id: str, *, cloud_usable: bool, local_only: bool = False
) -> IcomWriteClient | None:
    """The local way of a plant's writes now, or None for the cloud.

    ``local_only``: a plant without a cloud whose local control is switched
    on; its access writes locally whatever its stored choice.
    """
    snapshot = getattr(runtime, "snapshot", None)
    if snapshot is None:
        return None
    options = snapshot.to_options().get("connections", {})
    for binding_id, binding in snapshot.bindings.items():
        if binding.target_id != target_id or binding.adapter != LOCAL_KIND:
            continue
        connection = snapshot.connections.get(binding.connection_id)
        if connection is None or not is_icom_connection(connection.to_data()):
            continue
        mode = (
            WRITES_LOCAL_ONLY
            if local_only
            else local_write_mode(options.get(binding.connection_id))
        )
        if mode == WRITES_OFF or (mode == WRITES_CLOUD_OUTAGE and cloud_usable):
            return None
        driver = getattr(runtime, "connection_driver", lambda _key: None)(
            binding.connection_id
        )
        sources = getattr(driver, "sources", None)
        source = sources.get(binding_id) if isinstance(sources, dict) else None
        return IcomWriteClient(source, mode)
    return None
