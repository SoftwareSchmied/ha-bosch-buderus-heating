"""What entities show over a short cloud blip (H-B3-2, see ``cloud_hold``).

Both helpers are for the display of an entity. A write reads the setting again
from the gateway in its own request. After a failed cycle it is refused (the
display hold, ``control.refuse_in_hold``); a reading held over a request of its
own without an answer in an otherwise successful cycle is written as shown
(X72, ``coordinator.write_snapshot``), so a control that looks operable is.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, cast

from homeassistant.helpers.update_coordinator import DataUpdateCoordinator

from .coordinator import Freshness, ResourceSnapshot

if TYPE_CHECKING:
    from .coordinator import BoschBuderusDataUpdateCoordinator


def cloud_usable(coordinator: DataUpdateCoordinator[Any]) -> bool:
    """The last refresh succeeded, or its failure is still held.

    The replacement of ``CoordinatorEntity.available`` for entities that need a
    current cloud cycle, for every family (heating, air conditioner, wallbox).
    Without the hold (another kind of coordinator) it is exactly that.
    """
    if coordinator.last_update_success:
        return True
    holding = getattr(coordinator, "cloud_holding", None)
    return bool(holding()) if callable(holding) else False


def controls_usable(coordinator: DataUpdateCoordinator[Any]) -> bool:
    """``cloud_usable`` for a control, or (P16c.3) the controls of an iCom
    plant are read and written through its local access while the cloud
    cannot be used."""
    if cloud_usable(coordinator):
        return True
    local = getattr(coordinator, "controls_local", None)
    return bool(local()) if callable(local) else False


def local_control_snapshot(coordinator: object, path: str) -> ResourceSnapshot | None:
    """P16c.3: the current local reading of a control while the controls are
    kept on the local access; None otherwise."""
    local = getattr(coordinator, "local_control_snapshot", None)
    found = local(path) if callable(local) else None
    return found if isinstance(found, ResourceSnapshot) else None


def held_snapshot(
    coordinator: BoschBuderusDataUpdateCoordinator,
    path: str,
    *,
    awaiting: bool = False,
) -> ResourceSnapshot | None:
    """The stored snapshot; a reading whose request got no answer keeps its value.

    A current reading is returned as stored. A reading that failed without an
    answer for it (no connection, timeout, server error) and failed at most
    ``ReadPlan.hold_cycles`` times in a row is returned with its last good value as
    current, as long as that value is within its validity limit. An explicit
    answer for the reading (an error status, invalid data) and a longer failure
    leave the stored snapshot, which is not current. P16c.3: while the
    controls of an iCom plant are kept on its local access, their local
    reading comes before both. I194, only with ``awaiting`` (the entities
    that mark it with the attribute ``awaiting_confirmation``: number,
    select, switch and water heater): the last reading of a setting whose
    sent change awaits confirmation comes next
    (``coordinator.awaiting_snapshot``); every other entity keeps it
    unavailable until a reading decides.
    """
    snapshot = (coordinator.data or {}).get(path)
    if snapshot is None or (
        snapshot.available and snapshot.freshness is Freshness.FRESH
    ):
        return snapshot
    if (local := local_control_snapshot(coordinator, path)) is not None:
        # P16c.3: read through the local access while the cloud is down.
        return local
    waiting = getattr(coordinator, "awaiting_snapshot", None) if awaiting else None
    if callable(waiting) and (pending := waiting(path)) is not None:
        # I194: a sent change awaits confirmation; its last reading stays
        # shown (marked by the control) until a reading decides.
        return cast(ResourceSnapshot, pending)
    if snapshot.consecutive_failures > coordinator.read_plan.hold_cycles:
        return snapshot
    displayed = getattr(coordinator, "displayed_cloud_snapshot", None)
    if not callable(displayed):
        return snapshot
    shown: ResourceSnapshot | None = displayed(path)
    if shown is not None and shown.available and shown.freshness is Freshness.FRESH:
        return shown
    return snapshot
