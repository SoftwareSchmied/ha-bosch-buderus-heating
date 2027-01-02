"""P19.4: the Wi-Fi and LAN connection state of a wallbox gateway.

Only the two paths of ``GATEWAY_STATE_PATHS`` and the brand of the gateway
(L-30, ``GATEWAY_BRAND_PATH``) are read (``GATEWAY_READ_PATHS``), never a MAC
address, a network name or an identifier. Each is asked once after setup to learn
whether it answers; a path that answers with 403, 404 or 406 is not asked
again until the wallbox reports new software or the integration starts again,
and creates no entity. X83: any other refusal (428 or 423 concern the whole
gateway, not one path) or an unusable answer is asked again in the next
information interval. Afterwards a state is read again, in the information
interval (15 or 30 minutes), only while an enabled entity shows it. The value
is shown as reported (a short text); the diagnostics list the paths, never
the values.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from time import monotonic
from typing import TYPE_CHECKING, Final

from .pointt import PointTError
from .pointt.exceptions import ProtocolError, ResourceError
from .pointt.wallbox_paths import GATEWAY_READ_PATHS

if TYPE_CHECKING:
    from collections.abc import Callable

    from .pointt import PointTClient

# A connection state is a short word; anything longer is not shown.
MAX_STATE_LENGTH: Final = 32
# X83: the answers that mean a single path is not there for this wallbox; a
# single value of the wallbox with one of them is not asked again until new
# software either. Every other refusal is read again later.
REFUSED_FOR_GOOD: Final = frozenset({403, 404, 406})


def parse_state(path: str, payload: object) -> str | None:
    """The reported state as text; None for any other value. A non-object or
    an answer for another path is a protocol error."""
    if not isinstance(payload, dict):
        raise ProtocolError("Invalid wallbox gateway value envelope")
    identifier = payload.get("id")
    if identifier is not None and (
        not isinstance(identifier, str) or identifier.rstrip("/") != path
    ):
        raise ProtocolError("Wallbox gateway value answered for another path")
    value = payload.get("value")
    if (
        isinstance(value, str)
        and 0 < len(value.strip()) <= MAX_STATE_LENGTH
        and value.isprintable()
    ):
        return value.strip()
    return None


@dataclass(slots=True)
class ConnectionStates:
    """The last answers of the two state paths and when they were read."""

    values: dict[str, str | None] = field(default_factory=dict)
    received: dict[str, float] = field(default_factory=dict)
    errors: dict[str, str] = field(default_factory=dict)
    # X83: refused for a while; asked again once due.
    retry: dict[str, str] = field(default_factory=dict)
    demand: dict[str, int] = field(default_factory=dict)
    next_due: dict[str, float] = field(default_factory=dict)

    def want(self, path: str) -> Callable[[], None]:
        """An enabled entity shows this state until the returned function is
        called."""
        self.demand[path] = self.demand.get(path, 0) + 1

        def release() -> None:
            remaining = self.demand.get(path, 0) - 1
            if remaining > 0:
                self.demand[path] = remaining
            else:
                self.demand.pop(path, None)

        return release

    def new_software(self) -> None:
        """New software may answer a path an older one refused."""
        self.errors.clear()

    def _due(self, wanted: bool, now: float) -> list[str]:
        return [
            path
            for path in GATEWAY_READ_PATHS
            if path not in self.errors
            and self.next_due.get(path, 0) <= now
            and ((wanted and path not in self.received) or path in self.demand)
        ]

    async def read_due(
        self,
        client: PointTClient,
        gateway_id: str,
        *,
        wanted: bool,
        interval: float,
        tolerance: float = 0,
    ) -> None:
        """Ask each state that is due once; a transport or account problem
        ends the reads of this cycle."""
        getter = getattr(client, "get_wallbox_gateway_state", None)
        if getter is None:
            return
        for path in self._due(wanted, monotonic() + tolerance):
            try:
                payload = await getter(gateway_id, path)
                self.values[path] = parse_state(path, payload)
                self.received[path] = monotonic()
                self.retry.pop(path, None)
            except ResourceError as err:
                if err.status in REFUSED_FOR_GOOD:
                    self.errors[path] = f"http_{err.status}"
                    self.values.pop(path, None)
                else:
                    self.retry[path] = f"http_{err.status}"
            except ProtocolError:
                self.retry[path] = "invalid_payload"
            except PointTError:
                return
            self.next_due[path] = monotonic() + interval

    def diagnostics(self) -> dict[str, object]:
        """Paths only, never the states."""
        return {
            "known": sorted(self.received),
            "refused": dict(sorted(self.errors.items())),
            "retrying": dict(sorted(self.retry.items())),
            "polled": sorted(self.demand),
        }
