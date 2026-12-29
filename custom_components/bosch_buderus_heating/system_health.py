"""System health: the coarse state of the accesses, without any identifier."""

from __future__ import annotations

from collections import Counter
from datetime import datetime
from typing import Any

from homeassistant.components import system_health
from homeassistant.core import HomeAssistant, callback

from .access_behaviors import takes_api_key
from .access_types import is_cloud_kind
from .connection_status import access_facets, access_status
from .const import DOMAIN
from .entry_runtime import runtime_of
from .managed_entry import ManagedEntry


@callback
def async_register(
    hass: HomeAssistant, register: system_health.SystemHealthRegistration
) -> None:
    """Register the info callback."""
    register.async_register_info(system_health_info)


def _describe(states: Counter[str]) -> str:
    if not states:
        return "none"
    return ", ".join(f"{state}: {count}" for state, count in sorted(states.items()))


async def system_health_info(hass: HomeAssistant) -> dict[str, Any]:
    """State of the cloud and LAN accesses and the last successful update;
    with an access with a key (the Open Web API, OA-I-11) also the level of
    its request budget, never the key or a gateway."""
    cloud: Counter[str] = Counter()
    local: Counter[str] = Counter()
    budget: Counter[str] = Counter()
    latest: datetime | None = None
    for entry in hass.config_entries.async_entries(DOMAIN):
        runtime = runtime_of(entry)
        if not isinstance(runtime, ManagedEntry):
            continue
        for key, connection in runtime.connections.snapshot.connections.items():
            status = access_status(entry, key)
            (cloud if is_cloud_kind(connection.kind) else local)[status.state] += 1
            if takes_api_key(connection.kind):
                facets = access_facets(runtime.connections, key)
                level = facets.level if facets is not None else None
                budget[level or "unknown"] += 1
            if status.last_success is not None and (
                latest is None or status.last_success > latest
            ):
                latest = status.last_success
    info = {
        "cloud_accesses": _describe(cloud),
        "local_accesses": _describe(local),
    }
    if budget:
        info["open_web_api_budget"] = _describe(budget)
    info["last_successful_update"] = latest.isoformat() if latest else "none yet"
    return info
