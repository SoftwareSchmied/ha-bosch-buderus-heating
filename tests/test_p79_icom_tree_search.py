"""P79: an iCom system read without a cloud (tree mode) searches a part it
read before and misses after a start every hour as well, since it runs the
cloud's coordinator (P16b.1).

The entry runs through Home Assistant with its real platforms against the
simulated gateway (real HTTP and encryption) of the golden iCom plant; only
the clock of the coordinator is moved.
"""

from __future__ import annotations

from time import monotonic

import pytest

from custom_components.bosch_buderus_heating import coordinator as coordinator_module
from custom_components.bosch_buderus_heating.discovery_inventory import (
    HOURLY_RECOVERY_SECONDS,
    RECOVERY_SCHEDULE,
)
from tests.test_icom_local_plant import (
    GATEWAY_ID,
    OUTDOOR,
    cycle,
    registered,
    started,
    until,
    view_of,
)
from tests.test_icom_source import fast, gateway

__all__ = ("fast", "gateway")
pytestmark = pytest.mark.usefixtures(
    "enable_custom_integrations", "socket_enabled", "fast"
)
HOUR = HOURLY_RECOVERY_SECONDS


async def test_a_part_read_before_is_searched_every_hour_in_tree_mode(
    hass, gateway, monkeypatch
):
    entry, view = await started(hass, gateway)
    await cycle(hass, view)
    (entity,) = (
        item
        for key, item in registered(hass, entry).items()
        if key == f"{GATEWAY_ID}:gateway:outdoor_temperature"
    )
    assert hass.states.get(entity.entity_id).state != "unavailable"
    assert await hass.config_entries.async_unload(entry.entry_id)

    # The next start misses the part the inventory knows.
    gateway.path_status[OUTDOOR] = 404
    later = [0.0]
    monkeypatch.setattr(coordinator_module, "monotonic", lambda: monotonic() + later[0])
    assert await hass.config_entries.async_setup(entry.entry_id)
    await until(hass, lambda: len(entry.runtime_data.connections.target_views()) == 1)
    view = view_of(entry)
    await until(hass, lambda: view.last_update_success and bool(view.data))
    recovery = view.discovery_recovery
    assert recovery.state == "pending"
    assert recovery.missing == {OUTDOOR: "http_404"}
    assert recovery.known == {OUTDOOR}
    assert hass.states.get(entity.entity_id).state == "unavailable"

    # 5, 15 and 60 minutes, then every hour through the first day: one read
    # of the part each time.
    for delay in (*RECOVERY_SCHEDULE[:3], *range(2 * HOUR, 24 * HOUR + 1, HOUR)):
        asked = gateway.count(OUTDOOR)
        later[0] = delay + 1
        await cycle(hass, view)
        assert view.last_update_success
        assert gateway.count(OUTDOOR) == asked + 1, delay
    assert recovery.state == "hourly"
    assert (
        recovery.diagnostics(monotonic() + later[0])["next_attempt_in_seconds"] <= HOUR
    )

    # Within the hour it is not asked; after it, once.
    asked = gateway.count(OUTDOOR)
    later[0] += HOUR - 60
    await cycle(hass, view)
    assert gateway.count(OUTDOOR) == asked
    later[0] += 61
    await cycle(hass, view)
    assert gateway.count(OUTDOOR) == asked + 1

    # The gateway gives it again: found with the next hourly search, and the
    # entity is back without a reload.
    del gateway.path_status[OUTDOOR]
    later[0] += HOUR + 1
    await cycle(hass, view)
    await cycle(hass, view)
    assert recovery.state == "recovered"
    assert view.data[OUTDOOR].available
    assert hass.states.get(entity.entity_id).state != "unavailable"
    await hass.config_entries.async_unload(entry.entry_id)
