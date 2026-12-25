"""#131: the radio devices of a K30/K40 gateway read in turn (cloud).

Real coordinator cycles with a simulated clock (one wake-up a minute, half a
second each) and synthetic readings: two zones and N radio room devices,
each with a room temperature, a humidity and a battery state. Nothing here
confirms behaviour on a real gateway.
"""

from __future__ import annotations

import itertools
import math
from collections import Counter, defaultdict
from datetime import timedelta
from unittest.mock import AsyncMock

import pytest
from homeassistant.core import HomeAssistant

from custom_components.bosch_buderus_heating.const import DOMAIN, PollingProfile
from custom_components.bosch_buderus_heating.coordinator import (
    BoschBuderusDataUpdateCoordinator,
    ResourceSnapshot,
)
from custom_components.bosch_buderus_heating.icom_profile import ICOM_DEVICE_TYPE
from custom_components.bosch_buderus_heating.pointt import (
    BatchItemResult,
    Gateway,
    RequestMetrics,
    Resource,
    ServiceUnavailable,
)
from custom_components.bosch_buderus_heating.pointt.parsers import parse_resource
from custom_components.bosch_buderus_heating.radio_rotation import (
    EMPTY_PLAN,
    CloudRotation,
    device_of,
    device_order,
    next_turn,
    plan_round,
    round_turns,
)
from custom_components.bosch_buderus_heating.read_plan import APP_READ_PLAN
from custom_components.bosch_buderus_heating.resource_catalog import PollGroup
from tests.ha_test_helpers import MockConfigEntry
from tests.test_cloud_polling_plan import CYCLE, TICK, Clock, _patched

ZONES = ("/zones/zone1/averageCurrentTemperature", "/zones/zone2/currentRoomSetpoint")
# Devices, devices per minute and round length in minutes (the decision).
ROUNDS = {3: (3, 1), 13: (5, 3), 16: (4, 4), 30: (6, 5)}


# ------------------------------------------------------------------ helpers


def _reading(path: str, value: object, unit: str | None = None) -> Resource:
    raw: dict[str, object] = {
        "id": path,
        "type": "floatValue" if isinstance(value, float) else "stringValue",
        "value": value,
        "writeable": False,
    }
    if unit is not None:
        raw["unitOfMeasure"] = unit
    return parse_resource(raw)


def _device_paths(device: str) -> tuple[str, str]:
    return (f"/devices/{device}/roomtemperature", f"/devices/{device}/actualHumidity")


def _resources(count: int, *, first: int = 1) -> dict[str, Resource]:
    resources = {
        ZONES[0]: _reading(ZONES[0], 21.0, "C"),
        ZONES[1]: _reading(ZONES[1], 21.5, "C"),
    }
    for number in range(first, first + count):
        temperature, humidity = _device_paths(f"device{number}")
        resources[temperature] = _reading(temperature, 20.5, "C")
        resources[humidity] = _reading(humidity, 45.0, "%")
        battery = f"/devices/device{number}/battery"
        resources[battery] = _reading(battery, "BAT_NORMAL")
    return resources


class Cloud:
    """Answers bulk reads from its readings; a test may make it fail."""

    def __init__(self, resources: dict[str, Resource], clock: Clock) -> None:
        self.resources = resources
        self.clock = clock
        self.batches: list[tuple[float, tuple[str, ...]]] = []
        self.down = False
        self.statuses: dict[str, int] = {}

    async def bulk(self, gateway: str, paths) -> tuple[BatchItemResult, ...]:
        self.batches.append((self.clock.now, tuple(paths)))
        if self.down:
            raise ServiceUnavailable("simulated outage")
        return tuple(
            BatchItemResult(gateway, path, status)
            if (status := self.statuses.get(path)) is not None
            else BatchItemResult(gateway, path, 200, resource=self.resources[path])
            if path in self.resources
            else BatchItemResult(gateway, path, 404)
            for path in paths
        )

    def reads(self, start: float = 0.0) -> dict[str, list[float]]:
        found: dict[str, list[float]] = defaultdict(list)
        for at, paths in self.batches:
            if at >= start:
                for path in paths:
                    found[path].append(at)
        return found

    def devices_at(self, at: float) -> set[str]:
        return {
            device
            for stamp, paths in self.batches
            if stamp == at
            for path in paths
            if (device := device_of(path)) is not None and not path.endswith("/battery")
        }


def _coordinator(
    hass: HomeAssistant,
    clock: Clock,
    resources: dict[str, Resource],
    *,
    profile: PollingProfile = PollingProfile.STANDARD,
    device_type: str = "k40",
    read: bool = True,
) -> tuple[BoschBuderusDataUpdateCoordinator, Cloud, AsyncMock]:
    cloud = Cloud(resources, clock)
    client = AsyncMock()
    client.metrics = RequestMetrics()
    client.get_resources_bulk.side_effect = cloud.bulk
    entry = MockConfigEntry(domain=DOMAIN)
    entry.add_to_hass(hass)
    coordinator = BoschBuderusDataUpdateCoordinator(
        hass, client, Gateway("gateway-1", device_type=device_type), entry, profile
    )
    coordinator.resources = dict(resources)
    # As after the discovery: everything was just read (or nothing yet).
    coordinator.data = (
        {
            path: ResourceSnapshot(resource, True, clock.utc())
            for path, resource in resources.items()
        }
        if read
        else {}
    )
    coordinator._rebuild_poll_groups()
    coordinator._next_update = {
        group: clock.now + interval.total_seconds()
        for group, interval in coordinator._poll_intervals.items()
    }
    return coordinator, cloud, client


async def _minutes(coordinator, clock: Clock, minutes: int, check=None) -> None:
    """Real refreshes, one a minute; ``check`` runs after each one."""
    for _ in range(minutes):
        clock.now += TICK + CYCLE
        await coordinator.async_refresh()
        if check is not None:
            check()


def _unavailable(coordinator, paths) -> list[str]:
    return [
        path
        for path in paths
        if (shown := coordinator.display_snapshot(path)) is None or not shown.available
    ]


def _device_reads(cloud: Cloud, start: float) -> dict[str, list[float]]:
    reads = cloud.reads(start)
    found: dict[str, list[float]] = {}
    for path, stamps in reads.items():
        device = device_of(path)
        if device is not None and not path.endswith("/battery"):
            found.setdefault(device, sorted(set(stamps)))
    return found


# -------------------------------------------------------------- the plan


def test_device_paths_and_their_natural_order() -> None:
    assert device_of("/devices/device7/roomtemperature") == "device7"
    assert device_of("/devices/device7/etrv/status") == "device7"
    for path in (
        "/devices",
        "/devices/list",
        "/devices/device7",
        "/devices/list/0",
        "/devices/inclusionWhitelist/x",
        "/devices/productLookup/abc",
        "/zones/zone1/averageCurrentTemperature",
    ):
        assert device_of(path) is None, path
    ordered = sorted(["device10", "device2", "device1", "d"], key=device_order)
    assert ordered == ["d", "device1", "device2", "device10"]


@pytest.mark.parametrize(("count", "expected"), sorted(ROUNDS.items()))
def test_round_lengths_of_the_decision(count: int, expected) -> None:
    per_minute, minutes = expected
    assert round_turns(count, 60.0) == minutes
    plan = plan_round((f"device{n}" for n in range(1, count + 1)), minutes)
    assert plan.per_turn == per_minute
    load = Counter(plan.slots.values())
    assert max(load.values()) <= max(5, math.ceil(count / 5))
    assert sorted(load) == list(range(minutes))


def test_round_lengths_at_the_edges() -> None:
    assert [round_turns(n, 60.0) for n in (0, 1, 5, 6, 25, 26, 100)] == [
        1, 1, 1, 2, 5, 5, 5,
    ]  # fmt: skip
    # Cloud-friendly live group (two minutes): ten devices per turn, at most
    # two turns (four minutes, never above five).
    assert [round_turns(n, 120.0) for n in (3, 10, 11, 13, 40)] == [1, 1, 2, 2, 2]
    assert round_turns(5, 0) == 1


def test_the_order_is_stable_when_a_device_comes_or_goes() -> None:
    devices = [f"device{n}" for n in range(1, 14)]
    first = plan_round(devices, 3)
    assert first.devices(0) == tuple(f"device{n}" for n in range(1, 6))
    assert first.devices(1) == tuple(f"device{n}" for n in range(6, 11))
    assert first.devices(2) == ("device11", "device12", "device13")
    # A new device joins the turn with the fewest devices; nobody else moves.
    grown = plan_round([*devices, "device14"], 3, first)
    assert grown.slots["device14"] == 2
    assert all(grown.slots[d] == first.slots[d] for d in devices)
    # A removed device leaves the others where they are.
    shrunk = plan_round([d for d in devices if d != "device3"], 3, first)
    assert all(shrunk.slots[d] == first.slots[d] for d in shrunk.slots)
    assert "device3" not in shrunk.slots
    # A changed round length plans all devices again, evenly and in order.
    again = plan_round([*devices, "device14", "device15", "device16"], 4, first)
    assert Counter(again.slots.values()) == {0: 4, 1: 4, 2: 4, 3: 4}
    assert again.devices(0) == ("device1", "device2", "device3", "device4")
    # A turn that would get too full is planned again in order as well.
    crowded = RoundPlanStub.crowded()
    replanned = plan_round(crowded.slots, 2, crowded)
    assert Counter(replanned.slots.values()) == {0: 6, 1: 6}
    assert plan_round([], 3) == plan_round([], 3, first)
    assert EMPTY_PLAN.devices(0) == ()


class RoundPlanStub:
    @staticmethod
    def crowded():
        from types import MappingProxyType

        from custom_components.bosch_buderus_heating.radio_rotation import RoundPlan

        slots = {f"device{n}": 0 for n in range(1, 11)}
        slots |= {"device11": 1, "device12": 1}
        return RoundPlan(2, 10, MappingProxyType(slots))


def test_the_minute_of_a_turn() -> None:
    # Slot 1 of a round of three minutes from epoch 100: 160, 340, 520 ...
    assert next_turn(100.0, 1, 3, 100.0) == 160.0
    assert next_turn(100.0, 1, 3, 160.0) == 160.0
    assert next_turn(100.0, 1, 3, 160.5) == 340.0
    assert next_turn(100.0, 0, 1, 0.0) == 100.0


def test_cloud_rotation_without_devices() -> None:
    rotation = CloudRotation()
    rotation.update(("/zones/zone1/averageCurrentTemperature",), 60.0)
    assert rotation.devices == () and rotation.take_turn() == ()
    assert rotation.diagnostics()["devices"] == 0
    assert rotation.diagnostics()["round_seconds"] is None


# ------------------------------------------------- real cycles, the cloud


@pytest.mark.parametrize("count", sorted(ROUNDS))
async def test_each_device_comes_in_turn(hass: HomeAssistant, count: int) -> None:
    """3, 13, 16 and 30 devices: at most five a minute (⌈N/5⌉ above 25),
    each device every ⌈N/5⌉ minutes and at most every five, all its readings
    together; the zones stay every minute."""
    per_minute, minutes = ROUNDS[count]
    clock = Clock()
    coordinator, cloud, _client = _coordinator(hass, clock, _resources(count))
    with _patched(clock)[0], _patched(clock)[1], _patched(clock)[2]:
        await _minutes(coordinator, clock, 30)
    stamps = sorted({at for at, _ in cloud.batches})
    assert len(stamps) == 30
    for at in stamps:
        assert len(cloud.devices_at(at)) <= per_minute
        assert len(cloud.devices_at(at)) <= max(5, math.ceil(count / 5))
    reads = _device_reads(cloud, 0.0)
    assert len(reads) == count
    for device, times in reads.items():
        gaps = {round(b - a, 1) for a, b in itertools.pairwise(times)}
        assert gaps == {round(minutes * (TICK + CYCLE), 1)}, device
        assert times[0] - 1000.0 <= minutes * (TICK + CYCLE) + 1
        # Both readings of a device in the same request.
        temperature, humidity = _device_paths(device)
        assert cloud.reads()[temperature] == cloud.reads()[humidity]
    for zone in ZONES:
        assert len(cloud.reads()[zone]) == 30
    summary = coordinator.cloud_rate_summary()["radio_rotation"]
    assert summary["devices"] == count
    assert summary["devices_per_minute"] == per_minute
    assert summary["round_seconds"] == minutes * 60
    assert summary["paths"] == 2 * count
    assert summary["server_error_pauses"] == 0


async def test_validity_follows_the_round(hass: HomeAssistant) -> None:
    clock = Clock()
    coordinator, _cloud, _client = _coordinator(hass, clock, _resources(16))
    snapshot = coordinator.data["/devices/device1/roomtemperature"]
    assert coordinator.scheduled_interval(snapshot.resource.path) == (
        True,
        timedelta(minutes=4),
    )
    assert coordinator.validity_limit(snapshot) == timedelta(minutes=4) * (
        APP_READ_PLAN.validity(False)
    )
    zone = coordinator.data[ZONES[0]]
    assert coordinator.validity_limit(zone) == timedelta(minutes=1) * (
        APP_READ_PLAN.validity(False)
    )
    # The battery keeps its own group and is not read in turn.
    battery = coordinator.data["/devices/device1/battery"].resource
    assert coordinator.polling_group(battery) is not PollGroup.FAST
    assert coordinator._radio_round().device(battery.path) is None


async def test_no_device_becomes_unavailable_in_normal_operation_or_after_a_failure(
    hass: HomeAssistant,
) -> None:
    clock = Clock()
    resources = _resources(13)
    coordinator, cloud, _client = _coordinator(hass, clock, resources)
    paths = [path for path in resources if device_of(path) is not None]
    gone: list[tuple[float, list[str]]] = []

    def check() -> None:
        if missing := _unavailable(coordinator, paths):
            gone.append((clock.now, missing))

    with _patched(clock)[0], _patched(clock)[1], _patched(clock)[2]:
        await _minutes(coordinator, clock, 20, check)
        # One failed cycle: the turn of five devices is lost.
        cloud.down = True
        await _minutes(coordinator, clock, 1, check)
        cloud.down = False
        await _minutes(coordinator, clock, 20, check)
        # A single failed reading of one device in its turn.
        cloud.statuses["/devices/device4/roomtemperature"] = 404
        await _minutes(coordinator, clock, 3, check)
        cloud.statuses.clear()
        await _minutes(coordinator, clock, 10, check)
    assert not [
        item for item in gone if "/devices/device4/roomtemperature" not in item[1]
    ]


async def test_a_cloud_outage_and_its_recovery(hass: HomeAssistant) -> None:
    """During a long outage the readings expire as before; the first cycle
    that answers again reads every expired device at once, then the turns go
    on with at most five devices a minute."""
    clock = Clock()
    resources = _resources(13)
    coordinator, cloud, _client = _coordinator(hass, clock, resources)
    paths = [path for path in resources if device_of(path) is not None]
    with _patched(clock)[0], _patched(clock)[1], _patched(clock)[2]:
        await _minutes(coordinator, clock, 5)
        cloud.down = True
        await _minutes(coordinator, clock, 15)
        assert coordinator.last_update_success is False
        assert len(_unavailable(coordinator, paths)) == 26
        # The breaker may pause requests; wait until the cloud is asked again.
        recovered = await _recover(coordinator, cloud, clock)
        assert len(cloud.devices_at(recovered)) == 13
        assert _unavailable(coordinator, paths) == []
        await _minutes(coordinator, clock, 6)
    stamps = sorted({at for at, _ in cloud.batches if at > recovered})
    assert stamps and all(len(cloud.devices_at(at)) <= 5 for at in stamps)
    assert coordinator.cloud_rate_summary()["radio_rotation"]["catch_up_devices"] >= 13


async def _recover(coordinator, cloud: Cloud, clock: Clock) -> float:
    """Wakes up each minute until the cloud is asked again and answers."""
    cloud.down = False
    for _ in range(10):
        before = len(cloud.batches)
        await _minutes(coordinator, clock, 1)
        if len(cloud.batches) > before and coordinator.last_update_success:
            break
    assert coordinator.last_update_success is True
    return clock.now


@pytest.mark.parametrize("minutes", [5, 6, 7])
async def test_a_short_outage_makes_no_device_unavailable(
    hass: HomeAssistant, minutes: int
) -> None:
    """Failed cycles take back their turns: after an outage longer than a
    round and a wake-up every device is read, none expires in between."""
    clock = Clock()
    resources = _resources(13)
    coordinator, cloud, _client = _coordinator(hass, clock, resources)
    paths = [path for path in resources if device_of(path) is not None]
    seen: list[list[str]] = []
    with _patched(clock)[0], _patched(clock)[1], _patched(clock)[2]:
        await _minutes(coordinator, clock, 5)
        before = coordinator.cloud_rate_summary()["radio_rotation"]
        taken, caught = before["turns_taken"], before["catch_up_devices"]
        cloud.down = True
        await _minutes(coordinator, clock, minutes)
        # The failed cycles took their turns back.
        summary = coordinator.cloud_rate_summary()["radio_rotation"]
        assert summary["turns_taken"] == taken
        assert summary["catch_up_devices"] == caught
        recovered = await _recover(coordinator, cloud, clock)
        assert len(cloud.devices_at(recovered)) == 13
        await _minutes(
            coordinator,
            clock,
            9,
            check=lambda: seen.append(_unavailable(coordinator, paths)),
        )
    assert seen and all(found == [] for found in seen)


async def test_a_server_error_after_a_long_outage_keeps_an_expired_value_expired(
    hass: HomeAssistant,
) -> None:
    clock = Clock()
    resources = _resources(3)
    coordinator, cloud, _client = _coordinator(hass, clock, resources)
    failing = "/devices/device2/roomtemperature"
    with _patched(clock)[0], _patched(clock)[1], _patched(clock)[2]:
        await _minutes(coordinator, clock, 2)
        cloud.down = True
        await _minutes(coordinator, clock, 10)
        assert _unavailable(coordinator, [failing]) == [failing]
        cloud.statuses[failing] = 503
        await _recover(coordinator, cloud, clock)
        for _ in range(5):
            assert _unavailable(coordinator, [failing]) == [failing]
            await _minutes(coordinator, clock, 1)
    assert (
        coordinator.cloud_rate_summary()["radio_rotation"]["server_error_pauses"] >= 1
    )


async def test_a_gap_in_the_wake_ups_reads_every_device(hass: HomeAssistant) -> None:
    """Wake-ups left out for longer than a round and a wake-up (a pause of
    the cloud requests): every device is read once, its readings still valid;
    a shorter gap keeps the turns."""
    clock = Clock()
    coordinator, cloud, _client = _coordinator(hass, clock, _resources(13))
    with _patched(clock)[0], _patched(clock)[1], _patched(clock)[2]:
        await _minutes(coordinator, clock, 3)
        clock.now += 150.0  # shorter than three minutes and one wake-up
        await _minutes(coordinator, clock, 1)
        assert len(cloud.devices_at(clock.now)) == 5
        clock.now += 270.0
        await _minutes(coordinator, clock, 1)
        assert len(cloud.devices_at(clock.now)) == 13
        await _minutes(coordinator, clock, 3)
    stamps = sorted({at for at, _ in cloud.batches})
    assert sorted(len(cloud.devices_at(at)) for at in stamps[-3:]) == [3, 5, 5]
    assert len(set().union(*(cloud.devices_at(at) for at in stamps[-3:]))) == 13
    assert coordinator.cloud_rate_summary()["radio_rotation"]["catch_up_devices"] == 13


async def test_the_first_cycle_reads_every_device(hass: HomeAssistant) -> None:
    clock = Clock()
    coordinator, cloud, _client = _coordinator(hass, clock, _resources(13), read=False)
    with _patched(clock)[0], _patched(clock)[1], _patched(clock)[2]:
        await _minutes(coordinator, clock, 4)
    stamps = sorted({at for at, _ in cloud.batches})
    assert len(cloud.devices_at(stamps[0])) == 13
    # Then the turns from the second one on (the first was in the first cycle).
    assert [len(cloud.devices_at(at)) for at in stamps[1:]] == [5, 3, 5]


async def test_a_restart_spreads_the_devices_again(hass: HomeAssistant) -> None:
    clock = Clock()
    resources = _resources(13)
    first, cloud, _client = _coordinator(hass, clock, resources)
    with _patched(clock)[0], _patched(clock)[1], _patched(clock)[2]:
        await _minutes(first, clock, 7)
        # A new coordinator after a restart (its discovery read everything).
        second, cloud, _client = _coordinator(hass, clock, resources)
        start = clock.now
        await _minutes(second, clock, 3)
    reads = _device_reads(cloud, start)
    assert len(reads) == 13
    assert [
        len(cloud.devices_at(at)) for at in sorted({a for a, _ in cloud.batches})
    ] == [5, 5, 3]
    assert set(reads["device1"]) == {start + TICK + CYCLE}
    assert set(reads["device13"]) == {start + 3 * (TICK + CYCLE)}


async def test_a_device_added_or_removed_moves_no_other(hass: HomeAssistant) -> None:
    clock = Clock()
    resources = _resources(13)
    coordinator, cloud, _client = _coordinator(hass, clock, resources)

    def phases(start: float) -> dict[str, int]:
        return {
            device: round((times[0] - start) / (TICK + CYCLE)) % 3
            for device, times in _device_reads(cloud, start).items()
        }

    with _patched(clock)[0], _patched(clock)[1], _patched(clock)[2]:
        await _minutes(coordinator, clock, 6)
        before = phases(1000.0)
        # A fourteenth device (its discovery read it just now).
        added = _resources(1, first=14)
        cloud.resources.update(added)
        coordinator.resources.update(added)
        for path, resource in added.items():
            coordinator.data[path] = ResourceSnapshot(resource, True, clock.utc())
        coordinator._rebuild_poll_groups()
        start = clock.now
        await _minutes(coordinator, clock, 6)
        after = phases(start)
        # And one less.
        for path in _device_paths("device3"):
            coordinator.resources.pop(path)
        coordinator._rebuild_poll_groups()
        start = clock.now
        await _minutes(coordinator, clock, 6)
        later = phases(start)
    shift = (after["device1"] - before["device1"]) % 3
    assert all((after[d] - before[d]) % 3 == shift for d in before)
    assert after["device14"] == after["device11"]
    assert "device3" not in later
    shift = (later["device1"] - after["device1"]) % 3
    assert all((later[d] - after[d]) % 3 == shift for d in later)


async def test_an_explicit_refresh_reads_every_device(hass: HomeAssistant) -> None:
    clock = Clock()
    coordinator, cloud, _client = _coordinator(hass, clock, _resources(13))
    with _patched(clock)[0], _patched(clock)[1], _patched(clock)[2]:
        await _minutes(coordinator, clock, 2)
        clock.now += TICK + CYCLE
        await coordinator.async_request_refresh()
        await hass.async_block_till_done()
        refreshed = cloud.batches[-1][0]
        assert len(cloud.devices_at(refreshed)) == 13
        await _minutes(coordinator, clock, 3)
    assert coordinator.cloud_rate_summary()["radio_rotation"]["full_reads"] == 1


async def test_a_change_of_a_device_reads_it_outside_its_turn(
    hass: HomeAssistant,
) -> None:
    clock = Clock()
    coordinator, cloud, _client = _coordinator(hass, clock, _resources(13))
    # The read follows with the next cycle here (no extra refresh at once).
    coordinator._request_switch_read = lambda: None
    with _patched(clock)[0], _patched(clock)[1], _patched(clock)[2]:
        await _minutes(coordinator, clock, 1)  # device1 to device5
        coordinator._read_radio_device_soon("/devices/device2/assignedHC")
        coordinator._read_radio_device_soon("/zones/zone1/name")
        assert coordinator._zone_follow_up == set(_device_paths("device2"))
        coordinator._cancel_zone_follow_up()
        coordinator._zone_follow_up_due(clock.utc())
        await _minutes(coordinator, clock, 1)  # device6 to device10, and 2
    assert cloud.devices_at(clock.now) == {f"device{n}" for n in (2, 6, 7, 8, 9, 10)}


async def test_the_cloud_friendly_profile_keeps_five_minutes(
    hass: HomeAssistant,
) -> None:
    clock = Clock()
    coordinator, cloud, _client = _coordinator(
        hass, clock, _resources(13), profile=PollingProfile.CLOUD_FRIENDLY
    )
    with _patched(clock)[0], _patched(clock)[1], _patched(clock)[2]:
        await _minutes(coordinator, clock, 20)
    for device, times in _device_reads(cloud, 0.0).items():
        gaps = {round(b - a) for a, b in itertools.pairwise(times)}
        assert gaps == {round(4 * (TICK + CYCLE))}, device
    summary = coordinator.cloud_rate_summary()["radio_rotation"]
    assert summary["round_seconds"] == 240 and summary["devices_per_turn"] == 7


async def test_an_icom_gateway_keeps_its_bus_devices_in_their_group(
    hass: HomeAssistant,
) -> None:
    clock = Clock()
    coordinator, _cloud, _client = _coordinator(
        hass, clock, _resources(13), device_type=ICOM_DEVICE_TYPE
    )
    with _patched(clock)[0], _patched(clock)[1], _patched(clock)[2]:
        await _minutes(coordinator, clock, 3)
    assert coordinator.cloud_rate_summary()["radio_rotation"]["devices"] == 0


# ------------------------------------------------------ V3: server errors


async def test_a_server_error_of_a_device_pauses_it_without_a_single_read(
    hass: HomeAssistant,
) -> None:
    clock = Clock()
    resources = _resources(3)
    coordinator, cloud, client = _coordinator(hass, clock, resources)
    failing = "/devices/device2/roomtemperature"
    cloud.statuses[failing] = 503
    with _patched(clock)[0], _patched(clock)[1], _patched(clock)[2]:
        await _minutes(coordinator, clock, 1)
        assert client.get_resource.await_count == 0
        first = clock.now
        await _minutes(coordinator, clock, 16)
    reads = cloud.reads()[failing]
    # Read once, paused 15 minutes, then read again (still in its turn).
    assert reads[0] == first
    assert all(
        at >= first + APP_READ_PLAN.gateway_timeout_pause.total_seconds()
        for at in reads[1:]
    )
    assert len(reads) == 2
    assert client.get_resource.await_count == 0
    # The humidity of the same device keeps its turn.
    assert len(cloud.reads()["/devices/device2/actualHumidity"]) == 17
    pauses = coordinator.cloud_rate_summary()["radio_rotation"]["server_error_pauses"]
    assert pauses == 2


async def test_one_server_error_of_a_device_never_makes_it_unavailable(
    hass: HomeAssistant,
) -> None:
    """One 5xx pauses the reading 15 minutes; its last value stays valid
    through the pause and until its next turn answers. A reading that fails
    again right after the pause expires as before."""
    clock = Clock()
    resources = _resources(3)
    coordinator, cloud, _client = _coordinator(hass, clock, resources)
    failing = "/devices/device2/roomtemperature"
    paths = [path for path in resources if device_of(path) is not None]
    cloud.statuses[failing] = 503
    with _patched(clock)[0], _patched(clock)[1], _patched(clock)[2]:
        await _minutes(coordinator, clock, 1)
        del cloud.statuses[failing]
        seen: list[list[str]] = []
        await _minutes(
            coordinator,
            clock,
            20,
            check=lambda: seen.append(_unavailable(coordinator, paths)),
        )
    assert seen and all(found == [] for found in seen)
    assert len(cloud.reads()[failing]) >= 2


async def test_a_lasting_server_error_of_a_device_still_expires(
    hass: HomeAssistant,
) -> None:
    clock = Clock()
    resources = _resources(3)
    coordinator, cloud, _client = _coordinator(hass, clock, resources)
    failing = "/devices/device2/roomtemperature"
    cloud.statuses[failing] = 503
    with _patched(clock)[0], _patched(clock)[1], _patched(clock)[2]:
        await _minutes(coordinator, clock, 15)
        assert _unavailable(coordinator, [failing]) == []
        await _minutes(coordinator, clock, 8)
        assert _unavailable(coordinator, [failing]) == [failing]
        assert _unavailable(coordinator, ["/devices/device2/actualHumidity"]) == []


@pytest.mark.parametrize(
    ("device_type", "path"),
    [
        (ICOM_DEVICE_TYPE, "/devices/device2/roomtemperature"),
        ("k40", "/devices/device2/battery"),
    ],
)
async def test_other_device_server_errors_keep_their_single_read(
    hass: HomeAssistant, device_type: str, path: str
) -> None:
    """V3 covers only the readings read in turn: the bus devices of an iCom
    gateway and the slower readings of a radio device keep the single read."""
    clock = Clock()
    coordinator, cloud, client = _coordinator(
        hass, clock, _resources(3), device_type=device_type
    )
    client.get_resource.side_effect = ServiceUnavailable("still failing")
    cloud.statuses[path] = 503
    coordinator._next_update = dict.fromkeys(coordinator._poll_intervals, clock.now)
    with _patched(clock)[0], _patched(clock)[1], _patched(clock)[2]:
        await _minutes(coordinator, clock, 1)
    assert client.get_resource.await_count == 1
    assert coordinator._negative_until.get(path) is None
    assert (
        coordinator.cloud_rate_summary()["radio_rotation"]["server_error_pauses"] == 0
    )


async def test_a_live_group_that_stays_due_in_the_cloud_friendly_profile(
    hass: HomeAssistant,
) -> None:
    """Wake-ups every minute, a live interval of two minutes: one turn every
    two minutes also while the group stays due."""
    clock = Clock()
    coordinator, cloud, _client = _coordinator(
        hass, clock, _resources(13), profile=PollingProfile.CLOUD_FRIENDLY
    )
    advance = coordinator._advance_groups
    coordinator._advance_groups = lambda groups, now: advance(
        tuple(group for group in groups if group is not PollGroup.FAST), now
    )
    with _patched(clock)[0], _patched(clock)[1], _patched(clock)[2]:
        await _minutes(coordinator, clock, 9)
    turns = [
        at for at in sorted({at for at, _ in cloud.batches}) if cloud.devices_at(at)
    ]
    assert all(len(cloud.devices_at(at)) <= 7 for at in turns)
    assert all(round(b - a) >= 2 * TICK for a, b in itertools.pairwise(turns))
    assert len(turns) >= 3


async def test_a_live_group_that_stays_due_keeps_five_devices_a_minute(
    hass: HomeAssistant,
) -> None:
    """A live group that never completes (a batch that keeps failing beside
    answered ones, a cycle over its budget) still takes one turn a minute and
    never reads every device each minute."""
    clock = Clock()
    coordinator, cloud, _client = _coordinator(hass, clock, _resources(13))
    advance = coordinator._advance_groups
    coordinator._advance_groups = lambda groups, now: advance(
        tuple(group for group in groups if group is not PollGroup.FAST), now
    )
    with _patched(clock)[0], _patched(clock)[1], _patched(clock)[2]:
        await _minutes(coordinator, clock, 8)
    stamps = sorted({at for at, _ in cloud.batches})
    assert len(stamps) == 8
    assert all(0 < len(cloud.devices_at(at)) <= 5 for at in stamps)
    assert all(len(times) >= 2 for times in _device_reads(cloud, 0.0).values())
    assert len(_device_reads(cloud, 0.0)) == 13
    assert coordinator.cloud_rate_summary()["radio_rotation"]["catch_up_devices"] == 0


async def test_a_server_error_elsewhere_still_gets_its_single_read(
    hass: HomeAssistant,
) -> None:
    clock = Clock()
    coordinator, cloud, client = _coordinator(hass, clock, _resources(3))
    client.get_resource.side_effect = ServiceUnavailable("still failing")
    cloud.statuses[ZONES[0]] = 503
    with _patched(clock)[0], _patched(clock)[1], _patched(clock)[2]:
        await _minutes(coordinator, clock, 1)
    assert client.get_resource.await_count == 1
    assert coordinator._negative_until.get(ZONES[0]) is None
