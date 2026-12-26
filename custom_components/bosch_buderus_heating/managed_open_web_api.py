"""Driver factory of the Open Web API: PLACEHOLDER of package OA-3.

Package OA-3 registers the kind ``open_web_api`` (access_types.py) and its
factory name in ``access_behaviors.DRIVER_FACTORIES``; managed_entry.py loads
this module with the integration (rule of AR-01). The real factory and
connection come with package OA-4a, which replaces this file.

Until then no access of this kind ever starts: the factory has the signature
of the other factories (hass, entry, runtime), and the connection it hands
out reports the fixed category "unsupported" before anything is sent, as for
a kind without a factory. No request, no session, no task.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING, Any

from .connection_runtime import ConnectionPhase, SourceFailure

if TYPE_CHECKING:
    from homeassistant.config_entries import ConfigEntry
    from homeassistant.core import HomeAssistant

    from .configuration import StoredBinding, StoredConnection
    from .connection_runtime import ConnectionRuntime, SourceDriver


class OpenWebApiDriverFactory:
    """Placeholder (OA-3): builds a connection that never starts."""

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
        return OpenWebApiConnection()


class OpenWebApiConnection:
    """Placeholder (OA-3): refuses to connect with "unsupported"."""

    async def connect(self) -> None:
        raise SourceFailure(ConnectionPhase.UNSUPPORTED)

    def source(self, binding_id: str, binding: StoredBinding) -> SourceDriver:
        raise SourceFailure(ConnectionPhase.UNSUPPORTED)

    async def close(self) -> None:
        """Nothing was opened."""
