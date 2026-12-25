"""The resource requests the polling, discovery and writes need of a cloud.

Without Home Assistant. ``PointTClient`` (and every client derived from it)
meets these protocols today; a further cloud provides its own client with the
same four requests.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Protocol

from .pointt import BatchItemResult, Resource
from .pointt.models import JsonValue
from .pointt.transport import RateLimitBackoff


class ResourceClient(Protocol):
    """Read, read in bulk, write one value and read a recording."""

    async def get_resource(
        self,
        gateway_id: str,
        path: str,
        *,
        fallback_reason: str | None = None,
    ) -> Resource: ...

    async def get_resources_bulk(
        self,
        gateway_id: str,
        paths: Sequence[str],
        *,
        chunk_size: int = ...,
        retryable: bool = ...,
        request_type: str | None = None,
    ) -> tuple[BatchItemResult, ...]: ...

    async def put_resource_value(
        self, gateway_id: str, path: str, value: JsonValue
    ) -> Resource | None: ...

    async def get_recording(
        self, gateway_id: str, path: str, interval: str
    ) -> JsonValue: ...


class BrakedResourceClient(ResourceClient, Protocol):
    """A client whose account brake is checked before a request is sent."""

    @property
    def backoff(self) -> RateLimitBackoff: ...
