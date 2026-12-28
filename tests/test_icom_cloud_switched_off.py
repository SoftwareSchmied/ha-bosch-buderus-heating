"""X152/X154 (#166): an iCom system with its cloud access switched off.

With its local iCom access on, the system is read in full through it, like a
system whose cloud access was removed: the same devices and entities, the
controls and the fault list local, no cloud request; the sign-in stays and
switching the cloud on again takes over the same entities. The entry runs
with its real platforms, the real PointT client against a synthetic cloud
serving the gateway's tree, and the simulated iCom gateway (real HTTP and
encryption). K30/K40 systems keep their view of the paired readings.
"""

import asyncio
import functools
import logging
from contextlib import asynccontextmanager
from copy import deepcopy
from types import SimpleNamespace

import pytest
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import entity_registry as er

from custom_components.bosch_buderus_heating import gateway_clock_action as clock_action
from custom_components.bosch_buderus_heating.can_holiday_action import (
    async_set_holiday,
)
from custom_components.bosch_buderus_heating.connection_status import (
    access_status,
    connection_description,
)
from custom_components.bosch_buderus_heating.const import DOMAIN
from custom_components.bosch_buderus_heating.icom_access import icom_connection_data
from custom_components.bosch_buderus_heating.icom_plant import IcomPlantCoordinator
from custom_components.bosch_buderus_heating.managed_pointt import (
    ManagedPointTCoordinator,
)
from custom_components.bosch_buderus_heating.plant_access import cloud_state
from custom_components.bosch_buderus_heating.rescan import request_rescan
from tests.test_connection_runtime import entry_for, settle
from tests.test_icom_local_plant import (
    CLOUD_ONLY,
    ROOM,
    cloud_entities,
    open_local_polling,
    tree_dialogs,
)
from tests.test_icom_source import (
    GATEWAY_PASSWORD,
    PRIVATE_PASSWORD,
    fast,
    gateway,
)
from tests.test_managed_pointt import Backend, eventually, running, source_for

__all__ = ("fast", "gateway")
# P82: passes of local readings at once; the pacing has tests of its own.
pytestmark = pytest.mark.usefixtures(
    "enable_custom_integrations", "socket_enabled", "fast", "local_passes_at_once"
)
GATEWAY_ID = "000123"


@pytest.fixture(autouse=True)
def loaded_integration(hass):
    hass.config.components.add(DOMAIN)


def bounded(test):
    """Fail within 90 s instead of hanging."""

    @functools.wraps(test)
    async def run(*args, **kwargs):
        async with asyncio.timeout(90):
            await test(*args, **kwargs)

    return run


class TreeBackend(Backend):
    """The cloud serves the tree of the simulated iCom gateway."""

    def __init__(self, gateway):
        super().__init__()
        self.gateway = gateway
        self.device_types = {GATEWAY_ID: "icom"}

    def resource(self, gateway, path):
        if gateway == GATEWAY_ID:
            return deepcopy(self.gateway.documents.get(path))
        return super().resource(gateway, path)


def icom_values(gateway, *, cloud_on=False, local_on=True):
    def configure(data, options):
        cloud = next(
            key
            for key, item in data["connections"].items()
            if item["kind"] == "singlekey_cloud"
        )
        options["connections"][cloud]["enabled"] = cloud_on
        # I1: the profile was chosen already (no restart of the connection).
        options["connections"][cloud]["icom_profile_revision"] = 1
        data["connections"]["local"] = {
            "kind": "k40_local",
            "auth_epoch": 0,
            "config_revision": 1,
            **icom_connection_data(
                host="127.0.0.1",
                port=gateway.port,
                gateway_password=GATEWAY_PASSWORD,
                private_password=PRIVATE_PASSWORD,
                gateway_id=GATEWAY_ID,
                local_id=GATEWAY_ID,
                verified_at=1.0,
            ),
        }
        options["bindings"]["local"]["enabled"] = local_on
        # The access belongs to the system of its gateway.
        first = data["bindings"]["local"]["target_id"]
        own = next(
            item["target_id"]
            for item in data["bindings"].values()
            if item["adapter"] == "pointt" and item["locator"]["value"] == GATEWAY_ID
        )
        if own != first:
            identity = data["targets"][first]["identities"].pop()
            data["targets"][own]["identities"].append(identity)
            data["bindings"]["local"]["target_id"] = own
            options["targets"][first]["read_order"].remove("local")
            options["targets"][own]["read_order"].insert(0, "local")

    return configure


@asynccontextmanager
async def plant(hass, backend, gateway, **kwargs):
    entry, cloud, _ = entry_for(hass)
    data, options = deepcopy(dict(entry.data)), deepcopy(dict(entry.options))
    data["connections"][cloud]["credentials"]["expires_at"] = 10**12
    options["connections"][cloud]["polling_profile"] = "standard"
    for key, binding in data["bindings"].items():
        if binding["adapter"] == "bacon":
            options["bindings"][key]["enabled"] = False
    icom_values(gateway, **kwargs)(data, options)
    hass.config_entries.async_update_entry(
        entry, data=data, options=options, minor_version=2
    )
    async with running(hass, backend, defaults=True, restart=entry) as (
        _,
        _,
        owner,
        _,
    ):
        await owner.start_platforms()
        target = entry.data["bindings"]["local"]["target_id"]
        yield SimpleNamespace(entry=entry, cloud=cloud, target=target, owner=owner)


def runtime(p):
    return p.owner.connections


def view(p):
    return runtime(p).target_views().get(p.target)


def access(p):
    driver = runtime(p).connection_driver("local")
    return driver.sources.get("local") if driver is not None else None


def switch(p, enabled):
    management = runtime(p).management
    management.set_enabled(management.edit(p.cloud), enabled)


def registered(hass, p):
    return {
        item.unique_id: item
        for item in er.async_entries_for_config_entry(
            er.async_get(hass), p.entry.entry_id
        )
    }


def entity(p, unique_id):
    item = registered(p.owner.hass, p).get(unique_id)
    controller = p.owner.platforms._platforms.get(item.domain) if item else None
    return controller.platform.entities.get(item.entity_id) if controller else None


async def tree_view(hass, p):
    await eventually(
        lambda: isinstance(view(p), IcomPlantCoordinator) and bool(view(p).data)
    )
    await eventually(lambda: ROOM in registered(hass, p))
    return view(p)


def room_value(hass, p):
    state = hass.states.get(registered(hass, p)[ROOM].entity_id)
    return state.state if state else None


def cloud_publishes(p):
    source = source_for(p.owner, GATEWAY_ID)
    return isinstance(source, ManagedPointTCoordinator) and bool(source.data)


def cloud_calls(backend):
    return [call for call in backend.calls if call[0] in ("gateways", "bulk")]


# ------------------------------------------------------------- at the start


@bounded
async def test_a_switched_off_cloud_reads_the_system_in_full_locally(
    hass, gateway, caplog
):
    caplog.set_level(logging.WARNING)
    backend = TreeBackend(gateway)
    async with plant(hass, backend, gateway) as p:
        current = await tree_view(hass, p)
        assert current.for_switched_off_cloud and current.cloud_switched_off
        assert runtime(p).switched_off_tree(p.target)
        # The access reads only for the view: no readings of its own.
        await eventually(lambda: access(p).tree_mode())
        await eventually(
            lambda: runtime(p).local_state("local").current_observations == ()
        )
        # The entities of a system read in full (like without a cloud):
        # every one of the cloud, without the cloud's own request counters.
        entities = registered(hass, p)
        wanted = {key for key in cloud_entities() if not CLOUD_ONLY.fullmatch(key)}
        await eventually(lambda: wanted <= set(registered(hass, p)))
        entities = registered(hass, p)
        assert len(entities) == len(set(entities))
        await eventually(
            lambda: (
                room_value(hass, p)
                == str(
                    gateway.documents["/heatingCircuits/hc1/roomtemperature"]["value"]
                )
            )
        )
        # One view reads the gateway: no held view of the cloud binding.
        assert not runtime(p)._retained and not runtime(p)._dormant
        # The sign-in stays; nothing is asked of the cloud.
        assert p.cloud in p.entry.data["connections"]
        assert cloud_calls(backend) == []
        from custom_components.bosch_buderus_heating.diagnostics import (
            async_get_config_entry_diagnostics,
        )

        report = await async_get_config_entry_diagnostics(hass, p.entry)
        assert report["local_plant_targets"] == 1
        # X154: searching again searches through the access.
        assert current.rescan_state() == "ready"
        assert request_rescan(p.owner) == "planned"
    assert "Traceback" not in caplog.text


@bounded
async def test_the_access_counts_the_readings_of_the_view(hass, gateway):
    backend = TreeBackend(gateway)
    async with plant(hass, backend, gateway) as p:
        current = await tree_view(hass, p)
        await eventually(lambda: access(p).tree_mode())
        await tree_dialogs(hass, p.entry, "local", current)
        assert cloud_calls(backend) == []


@bounded
async def test_the_cloud_only_actions_ask_to_switch_the_cloud_on(hass, gateway):
    backend = TreeBackend(gateway)
    async with plant(hass, backend, gateway) as p:
        current = await tree_view(hass, p)
        with pytest.raises(ServiceValidationError) as raised:
            await clock_action._async_set_one(
                hass, current, {"confirm": True, "validate_only": False}
            )
        assert raised.value.translation_key == "action_needs_cloud_switched_on"
        from datetime import date

        with pytest.raises(ServiceValidationError) as raised:
            await async_set_holiday(
                current,
                "hc1",
                start=date(2031, 7, 1),
                end=date(2031, 7, 14),
                active=True,
            )
        assert raised.value.translation_key == "action_needs_cloud_switched_on"
        assert gateway.writes == [] and cloud_calls(backend) == []


@pytest.mark.parametrize("how", ["access_off", "unreachable"])
@bounded
async def test_without_a_usable_local_access_nothing_breaks(hass, gateway, caplog, how):
    """The local access off: no view of the system (today's behaviour). Not
    reachable: the view waits for the access, its entities without values."""
    caplog.set_level(logging.WARNING)
    backend = TreeBackend(gateway)
    if how == "unreachable":
        gateway.status = 503
    async with plant(hass, backend, gateway, local_on=how != "access_off") as p:
        await settle(hass)
        await asyncio.sleep(0.5)
        await settle(hass)
        if how == "access_off":
            assert not runtime(p).switched_off_tree(p.target)
            assert runtime(p).target_views() == {}
            assert ROOM not in registered(hass, p)
        else:
            assert runtime(p).switched_off_tree(p.target)
            await eventually(lambda: isinstance(view(p), IcomPlantCoordinator))
            # Back: the system shows up.
            gateway.status = None
            await tree_view(hass, p)
        assert cloud_calls(backend) == []
    assert "Traceback" not in caplog.text


# ---------------------------------------------------------- while running


@bounded
async def test_switching_on_hands_the_same_entities_to_the_cloud(hass, gateway):
    backend = TreeBackend(gateway)
    async with plant(hass, backend, gateway) as p:
        current = await tree_view(hass, p)
        entity_id = registered(hass, p)[ROOM].entity_id
        # The cloud is slow to answer: the view keeps reading meanwhile.
        backend.gates["gateways"] = asyncio.Event()
        switch(p, True)
        await eventually(lambda: runtime(p).tree_handover(p.target) is current)
        assert view(p) is None
        assert access(p).tree_mode()
        # #166: the access counts the readings of the held view meanwhile.
        assert access_status(p.entry, "local").known == len(current.data) > 0
        await settle(hass)
        assert hass.states.get(entity_id).state not in ("unavailable", "unknown")
        reads = gateway.count("/heatingCircuits/hc1/roomtemperature")
        current._next_update = {}
        await current.async_refresh()
        assert gateway.count("/heatingCircuits/hc1/roomtemperature") > reads
        # The cloud answers: it takes over the same entities.
        backend.gates["gateways"].set()
        await eventually(lambda: cloud_publishes(p))
        await eventually(lambda: runtime(p).tree_handover(p.target) is None)
        await eventually(lambda: not access(p).tree_mode())
        assert registered(hass, p)[ROOM].entity_id == entity_id
        await eventually(
            lambda: (
                # A stand-in without a source (OA-11a) may hold the entity
                # while the cloud builds it: it has no coordinator yet.
                getattr(entity(p, ROOM), "coordinator", None)
                is source_for(p.owner, GATEWAY_ID)
            )
        )
        assert runtime(p).target_views() == {}
        unique_ids = [item.unique_id for item in registered(hass, p).values()]
        assert len(unique_ids) == len(set(unique_ids))


@bounded
async def test_switching_off_again_before_the_cloud_answered_keeps_the_view(
    hass, gateway
):
    backend = TreeBackend(gateway)
    async with plant(hass, backend, gateway) as p:
        current = await tree_view(hass, p)
        backend.gates["gateways"] = asyncio.Event()
        switch(p, True)
        await eventually(lambda: runtime(p).tree_handover(p.target) is current)
        switch(p, False)
        # The same view, not built anew.
        await eventually(lambda: view(p) is current)
        assert runtime(p).tree_handover(p.target) is None
        assert access(p).tree_mode()
        backend.gates["gateways"].set()
        await settle(hass)
        assert view(p) is current and current.last_update_success


@bounded
async def test_switching_off_takes_the_cloud_entities_over_locally(hass, gateway):
    backend = TreeBackend(gateway)
    async with plant(hass, backend, gateway, cloud_on=True) as p:
        await eventually(lambda: cloud_publishes(p))
        await eventually(lambda: ROOM in registered(hass, p))
        entity_id = registered(hass, p)[ROOM].entity_id
        assert runtime(p).target_views() == {} and not access(p).tree_mode()
        # #166: beside the running cloud the access reads values of its own;
        # its menu and its dialog keep the interval.
        assert access_status(p.entry, "local").reads_tree is False
        text = connection_description(hass, p.entry, "local")
        assert "Target interval for live values: " in text
        assert "fixed intervals" not in text
        manager, result = await open_local_polling(hass, p.entry, "local")
        assert result["step_id"] == "local_polling"
        assert "interval" in result["data_schema"]({})
        manager.async_abort(result["flow_id"])
        # X154: beside a running cloud, the access searches as well.
        await eventually(lambda: access(p).rescan_state() == "ready")
        switch(p, False)
        current = await tree_view(hass, p)
        assert current.for_switched_off_cloud
        assert registered(hass, p)[ROOM].entity_id == entity_id
        await eventually(
            lambda: getattr(entity(p, ROOM), "coordinator", None) is current
        )
        await eventually(lambda: access(p).tree_mode())
        await tree_dialogs(hass, p.entry, "local", current)
        assert access(p).rescan_state() == "unavailable"  # the view searches
        await settle(hass)
        calls = len(cloud_calls(backend))
        current._next_update = {}
        await current.async_refresh()
        await settle(hass)
        assert len(cloud_calls(backend)) == calls  # nothing more from the cloud


@bounded
async def test_without_a_cloud_account_searching_again_discovers_locally(hass, gateway):
    """X154: an iCom system without a cloud account searches through its
    access: its view plans the discovery, read from the gateway."""
    from tests.test_icom_local_plant import started

    entry, current = await started(hass, gateway)
    reads = gateway.count("/heatingCircuits")
    assert request_rescan(entry.runtime_data) == "planned"
    current._next_update = {}
    await current.async_refresh()
    await eventually(lambda: gateway.count("/heatingCircuits") > reads)
    assert current.rescan_result != "planned"  # it ran
    await hass.config_entries.async_unload(entry.entry_id)


# --------------------------------------------------------------- K30/K40


@bounded
async def test_a_k40_system_keeps_its_held_view(hass):
    """Comparison: a K40 system with the cloud switched off is unchanged:
    no full view, the cloud binding's view held on its local readings."""
    from tests.test_local_backed import ReadingBackend
    from tests.test_local_only_mode import cloud_off, first_run

    backend = ReadingBackend()
    await first_run(hass, backend)
    async with running(hass, backend, configure=cloud_off()) as (_, _, owner, _):
        await owner.start_platforms()
        connections = owner.connections
        target = connections.snapshot.bindings["local"].target_id
        assert connections.cloud_state(target) == "off"
        assert not connections.switched_off_tree(target)
        assert connections.target_view_gateways() == {}
        await eventually(lambda: bool(connections._retained))
        assert connections.target_views() == {}
        assert not connections.local_tree_target(target)


# ------------------------------------------------------------------- rules


def test_the_cloud_state_of_a_target():
    from custom_components.bosch_buderus_heating.configuration import (
        load_configuration,
    )
    from custom_components.bosch_buderus_heating.configuration_migration import (
        convert_legacy_configuration,
    )
    from tests.test_configuration import OWNER, add_local, legacy

    snapshot = convert_legacy_configuration(
        OWNER, legacy(["000123", "gateway-b"], ["softener"]), {}
    )
    data, options = snapshot.to_data(), snapshot.to_options()
    target = add_local(data, options)
    cloud = next(iter(snapshot.connections))
    loaded = load_configuration(OWNER, data, options)
    assert cloud_state(loaded, target) == "on"
    options["connections"][cloud]["enabled"] = False
    assert cloud_state(loaded, target, options) == "off"
    for key, binding in data["bindings"].items():
        if binding["target_id"] == target and binding["adapter"] == "pointt":
            options["bindings"][key]["enabled"] = False
    # A deselected system is not "switched off": its cloud binding is out.
    assert cloud_state(loaded, target, options) is None
    assert cloud_state(loaded, "no-such-target", options) is None
