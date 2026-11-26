"""Review 6 of P16c: the controls' local reading during a cloud outage.

M1: a slow gateway with many readings leaves no gap in the controls (each
reading counts at once, the validity follows the length of a pass). H4: what
the local access reads itself is not read a second time. H1: failed readings
count for the access and end a pass. M2: a view kept for local readings while
the cloud needs a new sign-in (the real ``async_stop_source(retain=True)`` of
a managed coordinator) goes on reading its controls locally. S1: the tariff
optimisation locks a heating circuit on the local way as on the cloud way.

The coordinators are the real ones; the local access is the running access to
the simulated gateway (real HTTP and encryption); the cloud does not answer.
"""

import asyncio
import copy
from contextlib import ExitStack
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from custom_components.bosch_buderus_heating import coordinator as coordinator_module
from custom_components.bosch_buderus_heating import icom_source
from custom_components.bosch_buderus_heating.const import PollingProfile
from custom_components.bosch_buderus_heating.coordinator import ResourceSnapshot
from custom_components.bosch_buderus_heating.counter_selection import (
    counter_source_store,
)
from custom_components.bosch_buderus_heating.icom_write import (
    IcomWriteClient,
    write_route,
)
from custom_components.bosch_buderus_heating.local_selection import (
    LocalSelection,
    eligible_path,
)
from custom_components.bosch_buderus_heating.local_state import LocalCondition
from custom_components.bosch_buderus_heating.managed_pointt import (
    ManagedPointTCoordinator,
)
from custom_components.bosch_buderus_heating.number import (
    BoschBuderusNumber,
    build_number_descriptions,
)
from custom_components.bosch_buderus_heating.pointt import Gateway
from custom_components.bosch_buderus_heating.pointt.exceptions import (
    ServiceUnavailable,
)
from custom_components.bosch_buderus_heating.pointt.parsers import parse_resource
from custom_components.bosch_buderus_heating.variable_tariff import (
    TARIFF_ENABLE_PATH,
    TariffOptimisationActive,
)
from custom_components.bosch_buderus_heating.writes import assess_control
from tests.helpers.write_contract import ContractGateway, contract_coordinator
from tests.test_cloud_polling_plan import Clock, _patched
from tests.test_icom_local_write import local_values, ready, set_local_values
from tests.test_icom_source import fast, gateway, source, state, until

__all__ = ("fast", "gateway", "ready")
pytestmark = pytest.mark.usefixtures("enable_custom_integrations", "socket_enabled")

DHW = "/dhwCircuits/dhw1"
LEVEL = DHW + "/temperatureLevels/high"
HC_MODE = "/heatingCircuits/hc1/operationMode"
CYCLE = 60.0


def with_circuits(gateway, heating: int, hot_water: int) -> None:
    """More circuits on the gateway: copies of the first of each kind."""
    documents = gateway.documents
    for kind, first, count in (
        ("heatingCircuits", "hc1", heating),
        ("dhwCircuits", "dhw1", hot_water),
    ):
        prefix = f"/{kind}/{first}/"
        for number in range(2, count + 1):
            for path, document in list(documents.items()):
                if path.startswith(prefix) and "switchPrograms" not in path:
                    copied = path.replace(f"/{first}/", f"/{first[:-1]}{number}/", 1)
                    documents[copied] = {**copy.deepcopy(document), "id": copied}


def readings_of(gateway) -> list:
    found = []
    for path, document in gateway.documents.items():
        if path.startswith("/gateway") or "switchPrograms" in path:
            continue
        try:
            found.append(parse_resource(document, path=path))
        except Exception:  # a structure the cloud would show otherwise
            continue
    return found


def level_number(coordinator, hass) -> BoschBuderusNumber:
    (description,) = [
        item
        for item in build_number_descriptions(coordinator.resources)
        if item.resource_path == LEVEL
    ]
    number = BoschBuderusNumber(coordinator, description)
    number.hass = hass
    return number


def policy(resource):
    found = assess_control(resource).policy
    assert found is not None
    return found


async def local_values_off(hass, p):
    set_local_values(hass, p, False)
    await until(hass, lambda: local_values(p) is False)
    await until(hass, lambda: source(p).write_ready() is not None)


# ------------------------------------------------- M1: a slow gateway, many paths


@pytest.mark.parametrize(
    ("heating", "hot_water", "seconds", "at_least"),
    [(1, 1, 5.0, 28), (2, 1, 3.0, 46), (4, 2, 2.0, 88), (4, 2, 3.0, 88)],
)
async def test_a_slow_pass_over_many_readings_leaves_no_gap(
    hass, gateway, ready, monkeypatch, heating, hot_water, seconds, at_least
):
    with_circuits(gateway, heating, hot_water)
    await local_values_off(hass, ready)
    clock = Clock()
    with ExitStack() as stack:
        for item in _patched(clock):
            stack.enter_context(item)
        cloud = ContractGateway(*readings_of(gateway), gateway_id="000123")
        coordinator = contract_coordinator(hass, cloud, device_type="icom")
        coordinator.data = {
            path: ResourceSnapshot(snapshot.resource, True, clock.utc())
            for path, snapshot in coordinator.data.items()
        }
        coordinator.write_route = lambda: write_route(
            ready.runtime, ready.target, cloud_down=coordinator.cloud_unavailable()
        )
        cloud.client.get_resources_bulk.side_effect = ServiceUnavailable(503)
        cloud.client.get_resource.side_effect = ServiceUnavailable(503)
        coordinator._rebuild_poll_groups()
        assert len(coordinator._local_control_paths()) >= at_least
        number = level_number(coordinator, hass)
        samples: list[bool] = []
        started = [False]
        due = [clock.now]

        def sample() -> None:
            started[0] = started[0] or coordinator.controls_local()
            if started[0]:
                samples.append(number.available)

        async def cycles() -> None:
            # Real cycles every minute, also while a pass reads.
            while clock.now >= due[0]:
                due[0] += CYCLE
                coordinator._next_update = {}
                await coordinator.async_refresh()
                sample()

        original = IcomWriteClient.read_control
        last: list[str] = []
        at_once: list[bool] = []

        async def slow(self, gateway_id, path):
            if last and last[-1] == LEVEL and not at_once:
                # The reading counts at once, not only at the end of the pass.
                at_once.append(coordinator.local_control_snapshot(LEVEL) is not None)
            last.append(path)
            # Each reading costs the gateway time (simulated).
            clock.now += seconds
            found = await original(self, gateway_id, path)
            sample()
            await cycles()
            return found

        monkeypatch.setattr(IcomWriteClient, "read_control", slow)
        end = clock.now + 45 * 60
        while clock.now < end:
            if coordinator._local_controls_task is None:
                clock.now = max(clock.now, due[0])
                await cycles()
            await until(
                hass, lambda: coordinator._local_controls_task is None, seconds=60
            )
        await coordinator.async_shutdown()
    report = source(ready).write_stats.as_dict()["control_reads"]
    assert report["passes"] >= 3
    assert at_once == [True]
    assert len(samples) > 200
    # Not a single moment without the control during 45 minutes.
    assert samples.count(False) == 0


# --------------------------------------------- H4: nothing is read twice


async def test_what_the_access_reads_itself_is_not_read_again(hass, gateway, ready):
    await local_values_off(hass, ready)
    cloud = ContractGateway(*readings_of(gateway), gateway_id="000123")
    coordinator = contract_coordinator(hass, cloud, device_type="icom")
    coordinator.local_selection = LocalSelection(ready.runtime, ready.target)
    assert coordinator.local_selection.has_local_access
    coordinator.write_route = lambda: write_route(
        ready.runtime, ready.target, cloud_down=coordinator.cloud_unavailable()
    )
    paths = coordinator._local_control_paths()
    paired = [
        path
        for path, snapshot in coordinator.data.items()
        if eligible_path(path) and not snapshot.resource.metadata.writable
    ]
    assert paired
    assert not set(paired) & set(paths)
    # Writable settings and the circuits' other readings are read.
    assert LEVEL in paths and HC_MODE in paths
    # While the controls are kept local, a paired reading comes from the
    # access itself.
    cloud.client.get_resources_bulk.side_effect = ServiceUnavailable(503)
    cloud.client.get_resource.side_effect = ServiceUnavailable(503)
    coordinator._rebuild_poll_groups()
    coordinator._next_update = {}
    heard: list[int] = []
    remove = coordinator.async_add_listener(lambda: heard.append(1))
    await coordinator.async_refresh()
    await until(hass, lambda: coordinator._local_controls_task is None)
    remove()
    # The entities are told as each new reading arrives, not once at the end.
    assert len(heard) >= len(paths)
    assert coordinator.controls_local()
    temperature = DHW + "/actualTemp"
    await until(
        hass,
        lambda: (
            coordinator.local_selection.local_only(
                temperature, coordinator.data[temperature]
            )
            is not None
        ),
    )
    shown = coordinator.local_control_snapshot(temperature)
    assert shown is not None and shown.available
    # Each pass read exactly the paths without the paired ones.
    report = source(ready).write_stats.as_dict()["control_reads"]
    assert report["read"] == report["passes"] * len(paths)
    await coordinator.async_shutdown()


# ------------------------------------- H1: failures count and end a pass


async def test_failed_readings_end_a_pass_and_count_for_the_access(
    hass, gateway, ready, monkeypatch
):
    await local_values_off(hass, ready)
    cloud = ContractGateway(*readings_of(gateway), gateway_id="000123")
    coordinator = contract_coordinator(hass, cloud, device_type="icom")
    coordinator.write_route = lambda: write_route(
        ready.runtime, ready.target, cloud_down=coordinator.cloud_unavailable()
    )
    cloud.client.get_resources_bulk.side_effect = ServiceUnavailable(503)
    cloud.client.get_resource.side_effect = ServiceUnavailable(503)
    coordinator._rebuild_poll_groups()
    coordinator._next_update = {}
    await coordinator.async_refresh()
    await until(hass, lambda: coordinator._local_controls_task is None)
    assert coordinator.controls_local()
    paths = set(coordinator._local_control_paths())
    access = source(ready)
    assert access.pause_reason is None
    # The access's own readings are not due now; the gateway stops
    # answering, and the next pass of the controls is due.
    monkeypatch.setattr(icom_source.IcomSource, "period", lambda self, request: 3600)
    await asyncio.sleep(0.3)
    gateway.hang = True
    start = len(gateway.requests)
    coordinator._local_controls_read_at = None
    coordinator.async_update_listeners()
    await until(hass, lambda: coordinator._local_controls_task is None)
    asked = [item for item in gateway.requests[start:] if item in paths]
    # The access counts the failed readings like its own: two without an
    # answer pause it, and the pass ends before another request.
    assert len(asked) <= 2
    assert access.write_stats.as_dict()["control_reads"]["stopped"] >= 1
    await until(
        hass,
        lambda: (
            state(ready).condition
            in (LocalCondition.PAUSED, LocalCondition.UNAVAILABLE)
        ),
    )
    gateway.hang = False
    gateway._released.set()
    await coordinator.async_shutdown()


# ---------------------- M2: kept for local readings while the cloud signs in


async def test_a_view_kept_while_the_cloud_signs_in_keeps_its_controls(
    hass, gateway, ready, monkeypatch
):
    monkeypatch.setattr(coordinator_module, "LOCAL_CONTROL_READ_INTERVAL", 0.3)
    monkeypatch.setattr(coordinator_module, "LOCAL_CONTROL_READ_VALIDITY", 3.0)
    monkeypatch.setattr(coordinator_module, "ICOM_READ_BACK_DELAYS", (0.01,) * 4)
    await local_values_off(hass, ready)
    await counter_source_store(hass).async_initialize()
    host = SimpleNamespace(
        connection=SimpleNamespace(
            hass=hass,
            entry=ready.entry,
            configuration=SimpleNamespace(
                polling_profile=lambda: PollingProfile.STANDARD
            ),
            startup=None,
            connection_id="cloud",
            runtime=ready.runtime,
        ),
        binding=SimpleNamespace(target_id=ready.target),
        current=lambda: False,
        publish_partial=lambda _coordinator: None,
    )
    client = AsyncMock()
    client.get_resources_bulk.side_effect = ServiceUnavailable(503)
    client.get_resource.side_effect = ServiceUnavailable(503)
    view = ManagedPointTCoordinator(host, client, Gateway("000123", device_type="icom"))
    readings = readings_of(gateway)
    view.resources = {item.path: item for item in readings}
    view.data = {
        item.path: ResourceSnapshot(item, True, coordinator_module.datetime.now())
        for item in readings
    }
    view.room_controller_checked = True
    view.update_interval = None
    try:
        # The cloud needs a new sign-in: the source stops, its view is kept.
        await view.async_stop_source(retain=True)
        assert view.local_retained and view.cloud_unavailable()
        number = level_number(view, hass)
        await until(hass, view.controls_local)
        samples = []
        for _ in range(160):  # eight seconds, more than two validities
            samples.append(number.available)
            await asyncio.sleep(0.05)
        assert samples.count(False) == 0
        assert source(ready).write_stats.as_dict()["control_reads"]["passes"] >= 4
        # A change goes through the local access, never the cloud.
        start = len(gateway.writes)
        await number.async_set_native_value(58.0)
        assert gateway.writes[start:] == [("POST", LEVEL, 58.0)]
        client.put_resource_value.assert_not_called()
        # The view ends: no local reading of its controls any more.
        await view.async_release_retention()
        passes = source(ready).write_stats.as_dict()["control_reads"]["passes"]
        # Whatever asks it later, also once a pass would be due, the view
        # reads nothing any more.
        await asyncio.sleep(0.5)
        view.async_update_listeners()
        await asyncio.sleep(0.8)
        assert source(ready).write_stats.as_dict()["control_reads"]["passes"] == passes
        assert view._local_controls_timer is None
    finally:
        await view.async_release_retention()
        await view.async_shutdown()


# ------------------------------------------- S1: the tariff lock, both ways


def tariff(value: str):
    return parse_resource(
        {
            "id": TARIFF_ENABLE_PATH,
            "type": "stringValue",
            "value": value,
            "writeable": 1,
            "allowedValues": ["on", "off"],
        },
        path=TARIFF_ENABLE_PATH,
    )


@pytest.mark.parametrize("values", [True, False])
async def test_the_tariff_optimisation_locks_the_circuit_on_both_ways(
    hass, gateway, ready, values
):
    # The gateway does not offer the tariff reading locally; the cloud's last
    # reading says it is on.
    assert TARIFF_ENABLE_PATH not in gateway.documents
    set_local_values(hass, ready, values)
    await until(hass, lambda: local_values(ready) is values)
    await until(hass, lambda: source(ready).write_ready() is not None)
    mode = parse_resource(gateway.documents[HC_MODE], path=HC_MODE)
    cloud = ContractGateway(mode, tariff("on"), gateway_id="000123")
    coordinator = contract_coordinator(hass, cloud, device_type="icom")
    coordinator.write_route = lambda: write_route(
        ready.runtime, ready.target, cloud_down=coordinator.cloud_unavailable()
    )
    start = len(gateway.writes)
    with pytest.raises(TariffOptimisationActive):
        await coordinator.async_write_control(HC_MODE, "manual", policy(mode))
    assert gateway.writes[start:] == [] and cloud.write_count() == 0
    assert coordinator.last_write_route == ("local" if values else "cloud")


async def test_without_the_tariff_optimisation_the_local_way_writes(
    hass, gateway, ready
):
    set_local_values(hass, ready, True)
    await until(hass, lambda: local_values(ready) is True)
    await until(hass, lambda: source(ready).write_ready() is not None)
    mode = parse_resource(gateway.documents[HC_MODE], path=HC_MODE)
    cloud = ContractGateway(mode, tariff("off"), gateway_id="000123")
    coordinator = contract_coordinator(hass, cloud, device_type="icom")
    coordinator.write_route = lambda: write_route(
        ready.runtime, ready.target, cloud_down=coordinator.cloud_unavailable()
    )
    start = len(gateway.writes)
    await coordinator.async_write_control(HC_MODE, "manual", policy(mode))
    assert gateway.writes[start:] == [("POST", HC_MODE, "manual")]
    assert cloud.write_count() == 0
