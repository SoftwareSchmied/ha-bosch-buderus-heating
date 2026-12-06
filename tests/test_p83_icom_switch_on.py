"""P83: failure paths of an iCom system whose cloud is switched on again.

The cloud is switched on while its service fails for now: the source starts
from the stored inventory (P47) without a single value. The local view of
the system keeps reading until the cloud delivers (P74, decision 2A).
Real platforms, the real PointT client against a synthetic cloud and the
simulated iCom gateway, as in test_icom_cloud_switched_off.
"""

import asyncio

import pytest

from tests.test_connection_runtime import settle
from tests.test_icom_cloud_switched_off import (
    TreeBackend,
    access,
    bounded,
    cloud_publishes,
    plant,
    registered,
    room_value,
    runtime,
    switch,
    tree_view,
)
from tests.test_icom_local_plant import ROOM
from tests.test_icom_source import fast, gateway
from tests.test_managed_pointt import eventually

__all__ = ("fast", "gateway")
pytestmark = pytest.mark.usefixtures(
    "enable_custom_integrations", "socket_enabled", "fast"
)


@pytest.fixture(autouse=True)
def loaded_integration(hass):
    from custom_components.bosch_buderus_heating.const import DOMAIN

    hass.config.components.add(DOMAIN)


@bounded
async def test_a_cloud_failing_at_switch_on_keeps_the_local_view(hass, gateway, caplog):
    backend = TreeBackend(gateway)
    async with plant(hass, backend, gateway, cloud_on=True) as p:
        await eventually(lambda: cloud_publishes(p))
        await eventually(lambda: ROOM in registered(hass, p))
        entity_id = registered(hass, p)[ROOM].entity_id
        switch(p, False)
        current = await tree_view(hass, p)
        await eventually(lambda: access(p).tree_mode())
        await eventually(
            lambda: room_value(hass, p) not in (None, "unavailable", "unknown")
        )
        # The cloud is switched on while its service fails for now: the
        # source starts from its stored inventory, without any value.
        backend.status["gateways"] = 503
        calls = len(backend.calls)
        caplog.clear()
        switch(p, True)
        await eventually(lambda: ("gateways",) in backend.calls[calls:])
        await eventually(lambda: "starting with the inventory" in caplog.text)
        await settle_more(hass)
        # Until the cloud delivers, the same local view reads the system.
        assert runtime(p).tree_handover(p.target) is current
        assert access(p).tree_mode()
        assert hass.states.get(entity_id).state not in ("unavailable", "unknown")
        # The cloud answers again: it takes over the same entities.
        backend.status.pop("gateways")
        await eventually(lambda: runtime(p).tree_handover(p.target) is None, timeout=60)
        assert registered(hass, p)[ROOM].entity_id == entity_id


async def settle_more(hass):
    for _ in range(3):
        await settle(hass)
        await asyncio.sleep(0.2)
