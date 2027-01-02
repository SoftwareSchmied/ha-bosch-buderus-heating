"""Phase 9 entities of the additional cloud, by platform (one call each)."""

from __future__ import annotations

from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from ..platform_scope import DiscoveryLifecycle
from .access import BaconAccess
from .appliance_timers import track_timers
from .dhw_state import track_state
from .info_entities import track_details, track_faults
from .schedule_entities import track_schedules
from .softener_entities import track_controls


def track_more(
    entry: DiscoveryLifecycle,
    account: BaconAccess,
    async_add_entities: AddConfigEntryEntitiesCallback,
    platform: str,
) -> None:
    """The fault, details, water heater fields, timers, schedule and the
    water softener controls of one platform."""
    if platform == "binary_sensor":
        track_faults(entry, account, async_add_entities)
        track_state(entry, account, async_add_entities, platform)
        track_schedules(entry, account, async_add_entities)
    elif platform == "sensor":
        track_details(entry, account, async_add_entities)
        track_state(entry, account, async_add_entities, platform)
        track_timers(entry, account, async_add_entities, platform)
    elif platform == "number":
        track_timers(entry, account, async_add_entities, platform)
        track_controls(entry, account, async_add_entities, platform)
    elif platform in ("switch", "button"):
        track_controls(entry, account, async_add_entities, platform)
