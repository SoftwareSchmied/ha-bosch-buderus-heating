"""I1/I2: the diagnostics block of an iCom gateway.

Counts, sizes, fixed tokens and the component type numbers of
``/system/info`` only: no serial number, product name, version, value or
identifier of the installation.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Final

from .device_family import BUS_CAN, BUS_EMS1, BUS_NONE, BUS_PATH, bus_of
from .legacy_holidays import SYSTEM_INFO_PATH, icom_components

# The buses (read by ``device_family.bus_of``, like everywhere else) with
# which the system is expected to be possibly not supported by the cloud
# access (expected, untested).
POSSIBLY_UNSUPPORTED_BUSES: Final = frozenset({BUS_EMS1, BUS_CAN, BUS_NONE})
BUS_HINT: Final = "bus_possibly_unsupported_reported_values_only"


def _reading(snapshots: Mapping[str, Any], path: str) -> Any:
    snapshot = snapshots.get(path)
    if snapshot is None or not getattr(snapshot, "available", False):
        return None
    return getattr(snapshot, "resource", None)


def icom_diagnostics(
    snapshots: Mapping[str, Any],
    profile: Mapping[str, object],
    read_back_delays: tuple[float, ...],
    *,
    can_parts: Mapping[str, Mapping[str, int]] | None = None,
    holiday_writes: Mapping[str, object] | None = None,
) -> dict[str, object]:
    """The iCom block: load profile, components, bus and holiday rules.

    P17b (P17.2 l): on a CAN bus also `can_parts`, the counts per part of
    such a system (`legacy_bus_controls.can_diagnostics`), added to the
    block; the bus hint stays.
    """
    info = _reading(snapshots, SYSTEM_INFO_PATH)
    components = icom_components(info)
    bus_resource = _reading(snapshots, BUS_PATH)
    raw = getattr(bus_resource, "value", None)
    bus = bus_of(raw)
    return {
        "load_profile": {
            **profile,
            "read_back_delays": list(read_back_delays),
        },
        "system_info_read": info is not None,
        # Only the component type (Id) and its token (Tok).
        "system_components": [
            {"id": identifier, "token": token} for identifier, token in components.items
        ],
        "bus": None if raw is None else bus or "other",
        "bus_hint": BUS_HINT if bus in POSSIBLY_UNSUPPORTED_BUSES else None,
        "holiday_rules": {
            "status": "expected_untested",
            "hmi800_hp_light": components.hmi800_hp_light,
            "hidden_circuits": sorted(components.hidden_circuits),
        },
        **(
            {"can_parts": {part: dict(counts) for part, counts in can_parts.items()}}
            if can_parts is not None
            else {}
        ),
        # The ways the holiday changes took (counts and yes/no, no values).
        **(
            {"holiday_writes": dict(holiday_writes)}
            if holiday_writes is not None
            else {}
        ),
    }
