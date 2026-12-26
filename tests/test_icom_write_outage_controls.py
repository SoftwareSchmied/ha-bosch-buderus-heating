"""P16c.3: the controls of an iCom plant over a long cloud outage (beta).

The real coordinator runs its own cycles against a cloud that does not answer,
on a simulated clock, far beyond the display hold, the counter rule and the
validity of the last cloud readings. Its local access is the running access
to the simulated gateway (real HTTP and encryption, real time). The entities
are the real climate, water heater and number of the plant; their changes go
through the real write transaction. Nothing is set by hand but the clock.
"""

from contextlib import ExitStack

import pytest
from homeassistant.components.climate import HVACMode
from homeassistant.exceptions import HomeAssistantError

from custom_components.bosch_buderus_heating.coordinator import ResourceSnapshot
from custom_components.bosch_buderus_heating.heating_climate import (
    HeatingCircuitClimate,
)
from custom_components.bosch_buderus_heating.held_readings import controls_usable
from custom_components.bosch_buderus_heating.icom_write import write_route
from custom_components.bosch_buderus_heating.local_state import LocalCondition
from custom_components.bosch_buderus_heating.number import (
    BoschBuderusNumber,
    build_number_descriptions,
)
from custom_components.bosch_buderus_heating.pointt.exceptions import (
    ServiceUnavailable,
)
from custom_components.bosch_buderus_heating.pointt.parsers import parse_resource
from custom_components.bosch_buderus_heating.pointt_water_heater import (
    PointTWaterHeater,
)
from tests.helpers.write_contract import ContractGateway, contract_coordinator
from tests.test_cloud_polling_plan import Clock, _patched
from tests.test_icom_local_write import local_values, ready, set_local_values
from tests.test_icom_source import fast, gateway, source, state, until

__all__ = ("fast", "gateway", "ready")
pytestmark = pytest.mark.usefixtures("enable_custom_integrations", "socket_enabled")

HC = "/heatingCircuits/hc1"
DHW = "/dhwCircuits/dhw1"
LEVEL = DHW + "/temperatureLevels/high"
# Ten minutes between two cycles, eight cycles: well over an hour.
STEP = 600.0
CYCLES = 8


def cloud_of(gateway) -> ContractGateway:
    """The cloud holds the same readings as the gateway (as after a discovery)."""
    readings = []
    for path, document in gateway.documents.items():
        if path.startswith("/gateway") or "switchPrograms" in path:
            continue
        try:
            readings.append(parse_resource(document, path=path))
        except Exception:  # a structure the cloud would show otherwise
            continue
    return ContractGateway(*readings, gateway_id="000123")


def posts(gateway, start=0):
    return [item for item in gateway.writes[start:] if item[1] != "/gateway/uuid"]


@pytest.fixture
async def outage(hass, gateway, ready):
    """The plant's coordinator on the simulated clock, its cloud failing."""
    p = ready
    set_local_values(hass, p, False)
    await until(hass, lambda: local_values(p) is False)
    await until(hass, lambda: source(p).write_ready() is not None)
    clock = Clock()
    with ExitStack() as stack:
        for item in _patched(clock):
            stack.enter_context(item)
        cloud = cloud_of(gateway)
        coordinator = contract_coordinator(hass, cloud, device_type="icom")
        coordinator.data = {
            path: ResourceSnapshot(snapshot.resource, True, clock.utc())
            for path, snapshot in coordinator.data.items()
        }
        coordinator.write_route = lambda: write_route(
            p.runtime, p.target, cloud_down=coordinator.cloud_unavailable()
        )
        cloud.client.get_resources_bulk.side_effect = ServiceUnavailable(503)
        cloud.client.get_resource.side_effect = ServiceUnavailable(503)
        coordinator._rebuild_poll_groups()

        async def cycle():
            clock.now += STEP
            coordinator._next_update = {}
            await coordinator.async_refresh()
            await until(hass, lambda: coordinator._local_controls_task is None)

        cycle.clock = clock
        yield p, coordinator, cloud, cycle
        await coordinator.async_shutdown()


async def test_the_controls_stay_usable_and_change_locally_in_a_long_outage(
    hass, gateway, outage
):
    p, coordinator, cloud, cycle = outage
    for _ in range(CYCLES):
        await cycle()
    # A long outage: no hold, the counter rule and the readings' validity
    # are over; the cloud is still not answering.
    assert not coordinator.last_update_success
    assert coordinator.cloud_down_reason() is not None
    assert not coordinator.cloud_holding()
    assert coordinator.counter_cloud_unavailable()
    assert coordinator.displayed_cloud_snapshot(LEVEL).available is False
    # The controls are read and written through the local access.
    assert coordinator.controls_local() is True
    assert coordinator.control_status()[0] is None
    assert controls_usable(coordinator)
    climate = HeatingCircuitClimate(coordinator, HC)
    climate.hass = hass
    heater = PointTWaterHeater(coordinator, DHW)
    heater.hass = hass
    (level,) = [
        item
        for item in build_number_descriptions(coordinator.resources)
        if item.resource_path == LEVEL
    ]
    number = BoschBuderusNumber(coordinator, level)
    number.hass = hass
    assert climate.available and heater.available and number.available
    assert number.native_value == gateway.documents[LEVEL]["value"]
    # Changes through each of them, only through the local access.
    start = len(gateway.writes)
    await number.async_set_native_value(58.0)
    assert posts(gateway, start) == [("POST", LEVEL, 58.0)]
    start = len(gateway.writes)
    await climate.async_set_hvac_mode(HVACMode.HEAT)
    assert posts(gateway, start) == [("POST", HC + "/operationMode", "manual")]
    start = len(gateway.writes)
    await heater.async_set_operation_mode("high")
    assert posts(gateway, start) == [("POST", DHW + "/operationMode", "high")]
    start = len(gateway.writes)
    await heater.async_set_temperature(temperature=57.0)
    assert [path for _method, path, _value in posts(gateway, start)] == [LEVEL]
    assert gateway.documents[LEVEL]["value"] == 57.0
    assert cloud.write_count() == 0
    assert coordinator.last_write_route == "local"
    # Still no cloud after the changes; the next cycles keep it so.
    assert coordinator.cloud_down_reason() is not None
    for _ in range(2):
        await cycle()
    assert climate.available and heater.available and number.available
    assert number.native_value == 57.0
    report = source(p).write_stats.as_dict()
    assert report["first"] == {"local": 4}
    assert report["first_reasons"] == {"cloud_down_known": 4}
    assert report["control_reads"]["passes"] >= CYCLES


async def test_a_guarded_circuit_setting_changes_locally_in_a_long_outage(
    hass, gateway, outage
):
    """X72: a heating circuit setting that is checked against the control
    type of its circuit stays available and is written through the local
    access, its guard read live there; the cloud gets nothing."""
    from custom_components.bosch_buderus_heating import circuit_controls

    _p, coordinator, cloud, cycle = outage
    for _ in range(CYCLES):
        await cycle()
    assert coordinator.controls_local() is True
    guarded = [
        item
        for item in build_number_descriptions(coordinator.resources)
        if HC + "/controlType"
        in circuit_controls.guard_paths(item.resource_path, item.write_policy)
    ]
    assert guarded
    number = BoschBuderusNumber(coordinator, guarded[0])
    number.hass = hass
    assert number.available
    current = number.native_value
    assert current is not None
    step = number.native_step or 1.0
    target = (
        current + step if current + step <= number.native_max_value else current - step
    )
    start = len(gateway.writes)
    await number.async_set_native_value(target)
    assert posts(gateway, start) == [("POST", guarded[0].resource_path, target)]
    assert cloud.write_count() == 0


async def test_without_either_way_the_controls_are_unavailable(hass, gateway, outage):
    p, coordinator, _cloud, cycle = outage
    for _ in range(CYCLES):
        await cycle()
    number = BoschBuderusNumber(
        coordinator,
        next(
            item
            for item in build_number_descriptions(coordinator.resources)
            if item.resource_path == LEVEL
        ),
    )
    number.hass = hass
    assert number.available
    # The local access pauses as well: nothing can take a change.
    gateway.hang = True
    await until(
        hass,
        lambda: (
            state(p).condition in (LocalCondition.PAUSED, LocalCondition.UNAVAILABLE)
        ),
    )
    await cycle()
    assert coordinator.controls_local() is False
    assert coordinator.control_status()[0] is not None
    assert not number.available
    assert not HeatingCircuitClimate(coordinator, HC).available
    gateway.hang = False
    gateway._released.set()


async def test_a_local_reading_of_a_control_is_shown_for_six_minutes_only(
    hass, gateway, outage
):
    _p, coordinator, _cloud, cycle = outage
    for _ in range(3):
        await cycle()
    number = BoschBuderusNumber(
        coordinator,
        next(
            item
            for item in build_number_descriptions(coordinator.resources)
            if item.resource_path == LEVEL
        ),
    )
    number.hass = hass
    assert number.available
    # Time passes without a cycle, so without a new local reading.
    cycle.clock.now += 300
    assert number.available
    cycle.clock.now += 120
    assert coordinator.local_control_snapshot(LEVEL) is None
    assert not number.available


async def test_the_cloud_s_return_ends_the_local_controls(hass, gateway, outage):
    _p, coordinator, cloud, cycle = outage
    for _ in range(3):
        await cycle()
    assert coordinator.controls_local() is True
    # The cloud answers again: its readings decide alone.
    cloud.client.get_resources_bulk.side_effect = cloud._bulk
    cloud.client.get_resource.side_effect = cloud._single
    clock_cycles = 0
    while not coordinator.last_update_success and clock_cycles < 6:
        await cycle()
        clock_cycles += 1
    assert coordinator.last_update_success
    assert coordinator.controls_local() is False
    assert coordinator._local_controls == {}
    assert coordinator.local_control_snapshot(LEVEL) is None
    start = len(gateway.writes)
    number = BoschBuderusNumber(
        coordinator,
        next(
            item
            for item in build_number_descriptions(coordinator.resources)
            if item.resource_path == LEVEL
        ),
    )
    number.hass = hass
    await number.async_set_native_value(56.0)
    # local values are off: the cloud takes the change.
    assert cloud.write_count("PUT", LEVEL) == 1 and posts(gateway, start) == []


async def test_a_local_reading_in_an_outage_decides_the_wait_of_a_change(
    hass, gateway, outage
):
    """I194-18: in a long cloud outage the controls are read through the local
    access. A change the gateway takes over only after the read-back waits
    for confirmation; the next local reading of the controls confirms it
    late (before, only the end of the wait without a reading came)."""
    _p, coordinator, _cloud, cycle = outage
    for _ in range(CYCLES):
        await cycle()
    assert coordinator.controls_local() is True
    (level,) = [
        item
        for item in build_number_descriptions(coordinator.resources)
        if item.resource_path == LEVEL
    ]
    number = BoschBuderusNumber(coordinator, level)
    number.hass = hass
    gateway.ignore_writes = True
    start = len(gateway.writes)
    with pytest.raises(HomeAssistantError):
        await number.async_set_native_value(58.0)
    assert posts(gateway, start) == [("POST", LEVEL, 58.0)]
    assert coordinator.awaiting(LEVEL)
    # Taken over late by the gateway; the next local reading decides.
    gateway.value(LEVEL, 58.0)
    await cycle()
    assert not coordinator.awaiting(LEVEL)
    assert number.native_value == 58.0
    report = coordinator.write_confirmations.diagnostics()
    assert report["late_confirmed"] == 1 and report["not_read"] == 0
    assert posts(gateway, start) == [("POST", LEVEL, 58.0)]
