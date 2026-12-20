"""FX7R: a heat source's own counters of heating and hot water are read only
while an entity or a calculation needs them.

With one heat pump and no hint of a hybrid system its collections
(``/heatSources/hs1/emon/chConsumption``, ``dhwConsumption``) repeat the
gateway's collections of the same mode and get no entity (RV095 m16). No
calculation takes them either: the heat pump's own counters count only with a
burner share, or where the gateway's collection reports no electricity parts
of its own. They are then not read. The simulations use the anonymized cloud
inventory of the reference heat pump (K40RF gateway, MX400 controller) with
the heat source's collections added, and a simulated clock.
"""

from __future__ import annotations

from unittest.mock import AsyncMock, patch

import pytest
from homeassistant.core import HomeAssistant

from custom_components.bosch_buderus_heating.const import DOMAIN, PollingProfile
from custom_components.bosch_buderus_heating.coordinator import (
    BoschBuderusDataUpdateCoordinator,
    ResourceSnapshot,
)
from custom_components.bosch_buderus_heating.pointt import (
    Gateway,
    RequestMetrics,
    Resource,
    ResourceMetadata,
)
from custom_components.bosch_buderus_heating.resource_catalog import PollGroup
from tests.ha_test_helpers import MockConfigEntry
from tests.test_cloud_polling_plan import CYCLE, TICK, Clock, Cloud, _capture, _patched

GW_CH = "/heatSources/emon/chConsumption"
GW_DHW = "/heatSources/emon/dhwConsumption"
HS1_CH = "/heatSources/hs1/emon/chConsumption"
HS1_DHW = "/heatSources/hs1/emon/dhwConsumption"
HS1_TOTAL = "/heatSources/hs1/emon/totalConsumption"
MODES = (HS1_CH, HS1_DHW)
PARTS = {"outputProduced": 100.0, "compressor": 30.0, "eheater": 1.0}
HOUR = 60 * (TICK + CYCLE)


def _emon(path: str, parts: dict[str, float]) -> Resource:
    return Resource(
        path,
        values=tuple({key: value} for key, value in parts.items()),
        has_values=True,
        metadata=ResourceMetadata(resource_type="emonValue"),
    )


def _text(path: str, value: str) -> Resource:
    return Resource(
        path,
        value=value,
        has_value=True,
        metadata=ResourceMetadata(resource_type="stringValue"),
    )


def _heat_source_collections() -> tuple[Resource, ...]:
    return (
        _emon(HS1_TOTAL, PARTS),
        _emon(HS1_CH, PARTS),
        _emon(HS1_DHW, PARTS),
    )


def _plant(
    hass: HomeAssistant,
    clock: Clock,
    *extra: Resource,
    profile: PollingProfile = PollingProfile.STANDARD,
) -> tuple[BoschBuderusDataUpdateCoordinator, Cloud]:
    """The reference plant with its heat source's collections, as after the
    discovery: everything was just read."""
    resources = {
        **_capture(),
        **{item.path: item for item in (*_heat_source_collections(), *extra)},
    }
    cloud = Cloud(resources, clock)
    client = AsyncMock()
    client.metrics = RequestMetrics()
    client.get_resources_bulk.side_effect = cloud.bulk
    entry = MockConfigEntry(domain=DOMAIN)
    entry.add_to_hass(hass)
    coordinator = BoschBuderusDataUpdateCoordinator(
        hass, client, Gateway("gateway-1", device_type="k40"), entry, profile
    )
    coordinator.resources = dict(resources)
    coordinator.data = {
        path: ResourceSnapshot(resource, True, clock.utc())
        for path, resource in resources.items()
    }
    coordinator._rebuild_poll_groups()
    coordinator._next_update = {
        group: clock.now + interval.total_seconds()
        for group, interval in coordinator._poll_intervals.items()
    }
    return coordinator, cloud


async def _cycles(coordinator, clock: Clock, minutes: int) -> None:
    patches = _patched(clock)
    with patches[0], patches[1], patches[2]:
        for _ in range(minutes):
            clock.now += TICK + CYCLE
            coordinator.data = await coordinator._async_update_data_locked()
            coordinator._note_cycle_duration(CYCLE * 1000)
            coordinator.async_update_listeners()


def _last_hour(cloud: Cloud, clock: Clock) -> dict[str, list[float]]:
    return cloud.reads(clock.now - HOUR + 1, clock.now + 1)


def _count(reads: dict[str, list[float]], path: str) -> int:
    return len(reads.get(path, ()))


async def test_one_heat_pump_reads_no_mode_collections_of_its_heat_source(
    hass: HomeAssistant,
) -> None:
    """The reference plant: the heat source's collections of heating and hot
    water have no entity and no calculation takes them; they are not read.
    Its total and the gateway's collections keep their pace."""
    clock = Clock()
    coordinator, cloud = _plant(hass, clock)
    await _cycles(coordinator, clock, 120)
    reads = _last_hour(cloud, clock)
    assert [_count(reads, path) for path in MODES] == [0, 0]
    assert [_count(reads, path) for path in (HS1_TOTAL, GW_CH, GW_DHW)] == [12] * 3
    assert not any(path in MODES for path in cloud.reads(0, clock.now + 1))
    assert all(
        path not in paths
        for paths in coordinator._paths_by_group.values()
        for path in MODES
    )
    assert coordinator.cloud_rate_summary()["heat_source_collections_unread"] == 2


async def test_the_cloud_friendly_profile_leaves_them_out_as_well(
    hass: HomeAssistant,
) -> None:
    clock = Clock()
    coordinator, cloud = _plant(hass, clock, profile=PollingProfile.CLOUD_FRIENDLY)
    await _cycles(coordinator, clock, 120)
    reads = _last_hour(cloud, clock)
    assert [_count(reads, path) for path in MODES] == [0, 0]
    assert _count(reads, GW_CH) == 6


async def test_the_unread_collections_count_as_no_expired_reading(
    hass: HomeAssistant,
) -> None:
    """Their discovery copy expires like any reading of its group (a
    calculation never takes an old copy), but the diagnostics do not count
    them as expired readings: nothing asks for them."""
    clock = Clock()
    coordinator, _cloud = _plant(hass, clock)
    await _cycles(coordinator, clock, 60)
    patches = _patched(clock)
    with patches[0], patches[1], patches[2]:
        assert coordinator.displayed_cloud_snapshot(HS1_CH).available is False
        assert coordinator.diagnostics_summary()["resources_expired"] == 0


@pytest.mark.parametrize(
    "hint",
    [
        pytest.param(_text("/system/type", "hybman"), id="system-type-hybrid"),
        pytest.param(
            _text("/heatSources/hs1/type", "hybridBoiler"), id="heat-source-type"
        ),
        pytest.param(_text("/signals/HYBMAN.Status", "1"), id="hybrid-manager-signal"),
        pytest.param(_text("/heatSources/hybrid/activeHeatSource", "hs1"), id="hybrid"),
        pytest.param(_emon(GW_DHW, {**PARTS, "burner": 0.0}), id="burner-part-named"),
        pytest.param(_text("/heatSources/hs2/type", "Heatpump"), id="second-source"),
    ],
)
async def test_a_hint_of_a_hybrid_system_or_a_boiler_keeps_the_reads(
    hass: HomeAssistant, hint: Resource
) -> None:
    """Where the counters keep their entities (RV095B DEEP m16) they are
    read at their pace."""
    clock = Clock()
    coordinator, cloud = _plant(hass, clock, hint)
    await _cycles(coordinator, clock, 120)
    reads = _last_hour(cloud, clock)
    assert [_count(reads, path) for path in MODES] == [12, 12]
    assert coordinator.cloud_rate_summary()["heat_source_collections_unread"] == 0


async def test_a_burner_share_keeps_the_reads_for_the_calculations(
    hass: HomeAssistant,
) -> None:
    """A burner share known only to the calculations (the plant model, a
    local reading): the performance factors, the hot water charges and the
    environmental energy take the heat pump's own counters. They are read."""
    clock = Clock()
    coordinator, cloud = _plant(hass, clock)
    with patch(
        "custom_components.bosch_buderus_heating.burner_share.hybrid_detected",
        return_value=True,
    ):
        coordinator._rebuild_poll_groups()
        await _cycles(coordinator, clock, 120)
    reads = _last_hour(cloud, clock)
    assert [_count(reads, path) for path in MODES] == [12, 12]


@pytest.mark.parametrize(
    "parts",
    [
        pytest.param({"outputProduced": 100.0}, id="heat-only"),
        pytest.param({"outputProduced": 100.0, "electricity": 31.0}, id="electricity"),
        pytest.param({"outputProduced": 100.0, "compressor": 30.0}, id="no-heater"),
    ],
)
async def test_a_gateway_collection_without_its_electricity_parts_keeps_the_read(
    hass: HomeAssistant, parts: dict[str, float]
) -> None:
    """X112: a gateway's collection without its compressor and heater parts
    takes its environmental energy from the heat pump's own counters of the
    same mode: that mode is read, the other one is not."""
    clock = Clock()
    coordinator, cloud = _plant(hass, clock, _emon(GW_CH, parts))
    await _cycles(coordinator, clock, 120)
    reads = _last_hour(cloud, clock)
    assert [_count(reads, path) for path in MODES] == [12, 0]


async def test_a_hint_that_appears_later_reads_them_with_the_next_counters(
    hass: HomeAssistant,
) -> None:
    """A burner part the gateway's collection reports later: the next cycle
    that reads the counters reads the heat source's collections too, and
    they stay read for the rest of the run (an entity may show them now),
    also when the hint goes again."""
    clock = Clock()
    coordinator, cloud = _plant(hass, clock)
    await _cycles(coordinator, clock, 20)
    assert not any(path in MODES for path in cloud.reads(0, clock.now + 1))
    changed = clock.now
    cloud.resources[GW_DHW] = _emon(GW_DHW, {**PARTS, "burner": 0.0})
    await _cycles(coordinator, clock, 10)
    since = cloud.reads(changed, clock.now + 1)
    # Read with the first cycle that reads the counters after the change.
    assert since[HS1_CH] == since[HS1_DHW]
    assert 0 < since[HS1_CH][0] - since[GW_DHW][0] <= TICK + CYCLE + 1
    cloud.resources[GW_DHW] = _emon(GW_DHW, PARTS)
    await _cycles(coordinator, clock, 70)
    reads = _last_hour(cloud, clock)
    assert [_count(reads, path) for path in MODES] == [12, 12]


@pytest.mark.parametrize("source", ["registered", "icom"])
async def test_a_hint_known_from_registered_or_local_readings_keeps_the_reads(
    hass: HomeAssistant, source: str
) -> None:
    """The sensors judge the registered paths and the readings of a local
    iCom access as well: a hint there keeps the entities, so the reads."""
    clock = Clock()
    coordinator, cloud = _plant(hass, clock)
    hint = _text("/heatSources/hybrid/activeHeatSource", "hs1")
    patched = (
        patch.object(
            coordinator.startup_data, "registered_paths", return_value=(hint.path,)
        )
        if source == "registered"
        else patch.object(
            coordinator, "icom_supplement_resources", return_value={hint.path: hint}
        )
    )
    with patched:
        coordinator._rebuild_poll_groups()
        await _cycles(coordinator, clock, 120)
    reads = _last_hour(cloud, clock)
    assert [_count(reads, path) for path in MODES] == [12, 12]


async def test_a_failing_decision_reads_them(hass: HomeAssistant) -> None:
    """Reading as usual is the safe answer when the decision fails."""
    clock = Clock()
    coordinator, cloud = _plant(hass, clock)
    with patch(
        "custom_components.bosch_buderus_heating.counter_reads."
        "plant_repeated_collections",
        side_effect=RuntimeError("boom"),
    ):
        coordinator._rebuild_poll_groups()
        await _cycles(coordinator, clock, 60)
    reads = _last_hour(cloud, clock)
    assert [_count(reads, path) for path in MODES] == [12, 12]


async def test_the_group_of_an_unread_collection_stays_the_energy_group(
    hass: HomeAssistant,
) -> None:
    """Its validity follows the counters' group (it expires like them)."""
    clock = Clock()
    coordinator, _cloud = _plant(hass, clock)
    assert coordinator.polling_group(coordinator.resources[HS1_CH]) is PollGroup.ENERGY
