"""P85 (P83 B6): an iCom cloud access switched off, removed and added again.

X152 keeps the view of an iCom system whose cloud access is switched off for
that cloud switched on again, until it publishes (a handover without a gap).
P74 decision 4A: a cloud access removed and added again starts anew, after a
short rebuild, like any added cloud. The view built for the switched-off cloud
kept its mark after the removal, so a cloud added again took it over like one
switched on again. Now the removal clears the mark.

The entry runs with its real platforms, the real PointT client against a
synthetic cloud serving the gateway's tree, and the simulated iCom gateway
(real HTTP and encryption). Every value is synthetic.
"""

import asyncio
from copy import deepcopy

import pytest

from custom_components.bosch_buderus_heating.cloud_configuration import (
    _merge_targets,
)
from custom_components.bosch_buderus_heating.local_identity import CONTRACT
from tests.test_icom_cloud_switched_off import (
    GATEWAY_ID,
    ROOM,
    TreeBackend,
    bounded,
    cloud_publishes,
    loaded_integration,
    plant,
    registered,
    runtime,
    tree_view,
    view,
)
from tests.test_icom_source import fast, gateway
from tests.test_managed_pointt import eventually, source_for

__all__ = ("fast", "gateway", "loaded_integration")
pytestmark = pytest.mark.usefixtures(
    "enable_custom_integrations", "socket_enabled", "fast", "local_passes_at_once"
)


def _add_again(hass, p, record):
    """Signed in again: a new access selects the same system, as the add
    dialog stores it."""
    snapshot = runtime(p).management.current()
    data, options = snapshot.to_data(), snapshot.to_options()
    for item in data["targets"][p.target]["identities"]:
        if item["namespace"] == "local_system_gateway":
            item["evidence"] = "verified_local_setup"
            item["comparison_contract"] = CONTRACT
    data["connections"]["cloud-again"] = record
    options["connections"]["cloud-again"] = {
        "enabled": True,
        "polling_profile": "standard",
        "icom_profile_revision": 1,
    }
    _merge_targets(
        hass,
        p.entry.entry_id,
        data,
        options,
        "cloud-again",
        {GATEWAY_ID},
        set(),
        "",
        None,
    )
    data["revision"] += 1
    hass.config_entries.async_update_entry(p.entry, data=data, options=options)


@bounded
async def test_a_removed_and_added_cloud_starts_anew(hass, gateway):
    backend = TreeBackend(gateway)
    async with plant(hass, backend, gateway) as p:
        current = await tree_view(hass, p)
        assert current.for_switched_off_cloud
        record = deepcopy(p.entry.data["connections"][p.cloud])
        management = runtime(p).management
        management.remove(management.edit(p.cloud))
        # The system keeps its view (R1): the same one, no longer marked.
        await eventually(lambda: runtime(p).cloud_state(p.target) is None)
        await asyncio.sleep(0.2)
        assert view(p) is current
        assert not current.for_switched_off_cloud
        assert not current.retain_for_local()
        entity_id = registered(hass, p)[ROOM].entity_id

        # Added again while the cloud is slow to answer: no handover, the
        # view ends (a short rebuild, 4A).
        backend.gates["gateways"] = asyncio.Event()
        _add_again(hass, p, record)
        await eventually(lambda: view(p) is None)
        await asyncio.sleep(0.2)
        assert runtime(p).tree_handover(p.target) is None
        await eventually(lambda: current._ended)

        # The cloud answers and shows the same entities.
        backend.gates["gateways"].set()
        await eventually(lambda: cloud_publishes(p))
        assert registered(hass, p)[ROOM].entity_id == entity_id
        assert source_for(p.owner, GATEWAY_ID) is not current
