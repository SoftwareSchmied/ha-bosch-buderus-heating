"""L-05: a notice while the gateway loads or has not detected its system.

A PointT gateway reports in ``/gateway/dataProcessing/status`` whether it
has finished loading the data of the heating system (``completed``) and in
``/system/bus`` the bus it found (``Detecting`` while it searches,
``No_Bus`` without one). While it loads or has found no system, both are
read with every regular cycle and a repair notice says so; "not detected"
comes before "loading". An empty status says nothing and raises no notice,
and neither does a gateway without these paths. Room controllers and iCom
gateways keep their own handling. Pure logic without Home Assistant imports.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Final

from .pointt.models import Resource

DATA_PROCESSING_PATH: Final = "/gateway/dataProcessing/status"
BUS_PATH: Final = "/system/bus"
WATCHED_PATHS: Final = (DATA_PROCESSING_PATH, BUS_PATH)
SYSTEM_LOADING: Final = "system_loading"
SYSTEM_NOT_DETECTED: Final = "system_not_detected"
NOTICES: Final = (SYSTEM_LOADING, SYSTEM_NOT_DETECTED)
_NO_SYSTEM_BUSES: Final = frozenset({"detecting", "nobus"})


def _text(resource: Resource | None) -> str:
    value = resource.value if resource is not None else None
    return value.strip() if isinstance(value, str) else ""


@dataclass(frozen=True, slots=True)
class SystemState:
    """What the two readings say."""

    loading: bool = False
    completed: bool = False
    not_detected: bool = False

    @property
    def notice(self) -> str | None:
        """The repair notice to show, "not detected" first."""
        if self.not_detected:
            return SYSTEM_NOT_DETECTED
        if self.loading:
            return SYSTEM_LOADING
        return None


def system_state(readings: Mapping[str, Resource]) -> SystemState:
    """The state of current readings of the two paths (missing: unknown)."""
    status = _text(readings.get(DATA_PROCESSING_PATH)).casefold()
    bus = re.sub(r"[^a-z]", "", _text(readings.get(BUS_PATH)).casefold())
    return SystemState(
        loading=bool(status) and status != "completed",
        completed=status == "completed",
        not_detected=bus in _NO_SYSTEM_BUSES,
    )
