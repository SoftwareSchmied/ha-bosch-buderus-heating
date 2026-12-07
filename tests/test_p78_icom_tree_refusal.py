"""P78 (#166): an iCom system read without a cloud follows the cloud's rules
(P16b.1), so a reading the gateway gave before and then refuses (403) waits at
most an hour there as well, not a day, and comes back with its first answer.

The entry runs through Home Assistant with its real platforms against the
simulated gateway (real HTTP and encryption) of the golden iCom plant; only
the clock of the coordinator is moved for the pause.
"""

from __future__ import annotations

from time import monotonic

import pytest

from custom_components.bosch_buderus_heating import coordinator as coordinator_module
from custom_components.bosch_buderus_heating.coordinator import KNOWN_READING_PAUSE
from tests.test_icom_local_plant import (
    GATEWAY_ID,
    OUTDOOR,
    cycle,
    registered,
    started,
)
from tests.test_icom_source import fast, gateway

__all__ = ("fast", "gateway")
pytestmark = pytest.mark.usefixtures(
    "enable_custom_integrations", "socket_enabled", "fast"
)
HOUR = KNOWN_READING_PAUSE.total_seconds()


async def test_a_reading_the_gateway_refuses_waits_an_hour_in_tree_mode(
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
    later = [0.0]
    monkeypatch.setattr(coordinator_module, "monotonic", lambda: monotonic() + later[0])

    gateway.path_status[OUTDOOR] = 403
    for _ in range(2):
        view._circuit_open_until = 0.0
        await cycle(hass, view)
        assert view.last_update_success
    assert 0 < view.resource_pause_remaining_seconds(OUTDOOR) <= HOUR
    assert hass.states.get(entity.entity_id).state == "unavailable"
    asked = gateway.count(OUTDOOR)

    # Within the hour it is not asked; after it, it is asked again.
    later[0] = HOUR - 60
    await cycle(hass, view)
    assert gateway.count(OUTDOOR) == asked
    later[0] = HOUR + 1
    await cycle(hass, view)
    assert gateway.count(OUTDOOR) == asked + 1
    assert 0 < view.resource_pause_remaining_seconds(OUTDOOR) <= HOUR

    # The gateway gives it again: the entity is back with the next answer.
    del gateway.path_status[OUTDOOR]
    later[0] = 2 * HOUR + 2
    await cycle(hass, view)
    assert view.data[OUTDOOR].available
    assert OUTDOOR not in view._negative_until
    assert hass.states.get(entity.entity_id).state != "unavailable"
    await hass.config_entries.async_unload(entry.entry_id)
