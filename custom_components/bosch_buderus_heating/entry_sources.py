"""Resolve current sources without treating multiple connections as one account."""

from __future__ import annotations

from typing import Any, Final

from homeassistant.config_entries import ConfigEntry

from .access_types import access_type
from .capabilities import capable_coordinators
from .configuration import ConfigurationError, load_configuration
from .configuration_access import EntryConfiguration
from .coordinator import BoschBuderusDataUpdateCoordinator
from .entry_runtime import runtime_of
from .runtime import BoschBuderusRuntimeData

# The reason the dialogs of holidays and schedules end with for an entry
# without a cloud access.
CLOUD_ACCOUNT_ABORT: Final = "needs_cloud_account"
# Functions of the cloud account (the registry's account_features) the
# dialogs of holidays and schedules ask for (OA-UX-16).
HOLIDAYS: Final = "holidays"
SWITCH_PROGRAMS: Final = "switch_programs"


def pointt_coordinators(
    entry: ConfigEntry[Any], feature: str | None = None
) -> tuple[BoschBuderusDataUpdateCoordinator, ...] | None:
    """The cloud coordinators of the entry whose view carries the cloud
    account (Plan 3.5, ``capable_coordinators``), with ``feature`` only
    those whose account carries that function (OA-UX-16: holidays and
    schedules never through the Open Web API); None without a runtime."""
    from .managed_entry import ManagedEntry

    runtime = runtime_of(entry)
    if isinstance(runtime, BoschBuderusRuntimeData):
        return capable_coordinators(runtime.coordinators, feature)
    if isinstance(runtime, ManagedEntry):
        return capable_coordinators(
            (
                source
                for key in runtime.connections.snapshot.bindings
                if isinstance(
                    source := runtime.connections.source_data(key),
                    BoschBuderusDataUpdateCoordinator,
                )
            ),
            feature,
        )
    return None


def without_cloud_account(entry: ConfigEntry[Any]) -> bool:
    """Whether the entry has no cloud access at all, like a system set up
    without a cloud account (P16b). Holidays and schedules are changed only
    through the cloud, so their dialogs say so instead of asking to wait for
    settings that never come. An entry that cannot be read keeps its other
    messages."""
    if entry.version != 4:
        return False
    try:
        snapshot = load_configuration(
            entry.entry_id,
            entry.data,
            entry.options,
            version=entry.version,
            minor_version=entry.minor_version,
        )
    except ConfigurationError:
        return False
    # OA-UX-16: an access without the functions of the cloud account (the
    # Open Web API) is no cloud account for these dialogs (registry rows).
    return not any(
        (row := access_type(connection.kind)) is not None
        and row.role_in_plant == "cloud"
        and bool(row.account_features)
        for connection in snapshot.connections.values()
    )


def local_control_views(
    entry: ConfigEntry[Any],
) -> tuple[BoschBuderusDataUpdateCoordinator, ...]:
    """P16c: the systems without a cloud whose controls take changes through
    their local access (an iCom gateway), like their entities do."""
    from .managed_entry import ManagedEntry

    runtime = runtime_of(entry)
    if not isinstance(runtime, ManagedEntry):
        return ()
    return tuple(
        view
        for view in runtime.connections.target_views().values()
        if isinstance(view, BoschBuderusDataUpdateCoordinator)
        and getattr(view, "offers_controls", False) is True
    )


def notification_gateways(entry: ConfigEntry[Any]) -> tuple[str, ...]:
    """Include retained PointT targets even after their last access is removed."""
    if entry.version != 4:
        values = EntryConfiguration(entry).cloud_data().get("gateway_ids", [])
        if not isinstance(values, list):
            return ()
        return tuple(dict.fromkeys(item for item in values if isinstance(item, str)))
    snapshot = load_configuration(
        entry.entry_id,
        entry.data,
        entry.options,
        version=entry.version,
        minor_version=entry.minor_version,
    )
    from .plant_access import plant_gateway

    return tuple(
        dict.fromkeys(
            gateway
            for target in snapshot.targets.values()
            if (gateway := plant_gateway(target.kind, target.to_data())) is not None
        )
    )
