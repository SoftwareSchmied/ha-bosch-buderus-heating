"""X106: the coordinator members other modules read by name.

Several coordinators share one base (cloud, local view of a K40, iCom plant,
local plant) and not all of them have every member: the modules read these
with ``getattr(coordinator, "name", default)``, which a type check does not
see. ``CoordinatorView`` names them with their type, and a test makes sure that
every member read by name exists on a coordinator class and is listed here,
so a renamed member cannot switch a feature off without notice.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Mapping
from datetime import datetime, tzinfo
from typing import TYPE_CHECKING, Any, Protocol

if TYPE_CHECKING:
    from homeassistant.config_entries import ConfigEntry
    from homeassistant.core import HomeAssistant

    from .cloud_signals import CloudSignals
    from .coordinator import ResourceSnapshot, SnapshotSource
    from .discovery import DiscoveryDiagnostics
    from .discovery_inventory import DiscoveryInventory
    from .entity_use import EntityUse
    from .local_only import LocalOnlyDefinition
    from .local_pacing import LocalPassPacer
    from .local_selection import LocalSelection
    from .plant_model import PlantModel
    from .pointt import Gateway, Resource
    from .update_gate import PassMemo
    from .write_confirmation import AwaitingConfirmations


class CoordinatorView(Protocol):
    """The members read by name, with the coordinators that have them."""

    # Every coordinator.
    hass: HomeAssistant
    config_entry: ConfigEntry[Any] | None
    gateway: Gateway
    data: dict[str, ResourceSnapshot]
    resources: dict[str, Resource]
    holiday_timezones: Mapping[str, tzinfo | None]
    connection_id: str | None
    brand_hint: str | None
    read_only_view: bool
    last_write_route: str
    local_selection: LocalSelection | None
    discovery_diagnostics: DiscoveryDiagnostics
    cloud_signals: CloudSignals

    @property
    def missing_controls_named(self) -> int:
        """X149: the controls the repair notice names now."""
        ...

    entity_use: EntityUse | None
    pass_memo: PassMemo | None
    source: SnapshotSource | object
    assumed_fresh: Callable[[str], Resource | None]

    @property
    def assuming_stored(self) -> bool:
        """P71: deciding entity creation from the stored inventory."""
        ...

    displayed_cloud_snapshot: Callable[[str], ResourceSnapshot | None]
    # RV-OA-LL round 12: the Open Web API's source, whether it withholds the
    # reading of a path (refused, outside its positive list).
    withholds: Callable[[str], bool]
    local_control_snapshot: Callable[[str], ResourceSnapshot | None]
    # L-05: the holidays shown and the gateway's time, read by
    # ``circuit_off_rules`` for a holiday that switches a circuit off.
    displayed_holiday_resources: Callable[[], dict[str, Resource]]
    holiday_now: Callable[..., datetime]
    # X120: the cloud coordinators; read by ``update_gate.follow_clock``.
    async_add_clock_listener: Callable[[Callable[[], None]], Callable[[], None]]

    @property
    def writes_locally(self) -> bool: ...
    @property
    def controls_local(self) -> bool: ...
    @property
    def cloud_holding(self) -> bool: ...
    @property
    def control_status(self) -> tuple[str | None, datetime | None]: ...
    @property
    def rrc_program_admin_issue(self) -> str | None: ...

    # I194: the sent changes awaiting confirmation and the last reading of
    # such a setting (the cloud coordinators); read by
    # ``write_confirmation.awaiting_attributes`` and ``held_readings``.
    write_confirmations: AwaitingConfirmations
    awaiting_snapshot: Callable[[str], ResourceSnapshot | None]

    # Only the local view of a K40 (ManagedPointTCoordinator); the last three
    # are ended for every coordinator by the view's cancel helpers.
    local_refreshing: bool
    local_changed_paths: frozenset[str] | None
    inventory_view: bool
    _hold_task: asyncio.Task[None] | None
    _inventory_expiry: Callable[[], None] | None
    _local_passes: LocalPassPacer

    # The cloud coordinators; read by the clean-up of entries without a
    # source (``local_only_cleanup``): the plant and the pause after a 429.
    plant_model: PlantModel
    _cloud_backoff_until: float

    # Only a plant without a cloud account (iCom).
    without_cloud: bool
    # P16b.1: only an iCom system read in full through its local access
    # (``icom_plant``); the diagnostics give its readings their display codes.
    reads_gateway_tree: bool
    # X152: only an iCom view whose cloud access is switched off.
    cloud_switched_off: bool

    # 0f no. 26 (ON-2): the readings only the local access has, shown by a
    # cloud coordinator (``local_gap_fill``; read by the sensor platforms),
    # and the stored descriptions they take where they fit.
    local_gaps: Callable[[], dict[str, ResourceSnapshot]]
    # ON-2-T5: whether such a coordinator showed the reading of a path from
    # the local access alone since it was built (``lost_gap_source``).
    showed_local_gap: Callable[[str], bool]
    inventory: DiscoveryInventory | None
    # ON-2-T3: the paths the access of a cloud coordinator refused (the Open
    # Web API, REFUSED); read by the guards of a write (``write_guards``).
    refuses: Callable[[str], bool]
    # ON-N4 (K-4): the local single entities a view of a managed cloud built,
    # with their form, and those of the view that handed over to it
    # (managed_pointt; read by ``track_local_only_sensors``).
    local_only_forms: dict[str, LocalOnlyDefinition]
    carried_local_only: Mapping[str, LocalOnlyDefinition]


#: The names of the members of ``CoordinatorView``.
VIEW_MEMBERS = frozenset(
    {
        *CoordinatorView.__annotations__,
        *(
            name
            for name, member in vars(CoordinatorView).items()
            if isinstance(member, property)
        ),
    }
)
