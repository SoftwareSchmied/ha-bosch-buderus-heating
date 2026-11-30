"""X128 (rest): a failed request in the late discovery round.

The late reads (below refused sections, the readings the cloud does not list,
the targeted reads) that a failed request left unread are searched again on
the schedule of the search for missing parts, not only after the next start.
A late read the cloud then answers without data (refused or not there) is not
searched any more.

The cycles are real: a coordinator refreshes against a synthetic cloud with a
clock the tests move. Every value is synthetic.
"""

from __future__ import annotations

from homeassistant.core import HomeAssistant

from custom_components.bosch_buderus_heating.const import DOMAIN
from custom_components.bosch_buderus_heating.coordinator import (
    BoschBuderusDataUpdateCoordinator,
)
from custom_components.bosch_buderus_heating.discovery import DiscoveryDiagnostics
from custom_components.bosch_buderus_heating.discovery_inventory import (
    RECOVERY_SCHEDULE,
)
from custom_components.bosch_buderus_heating.pointt import (
    Gateway,
    Resource,
    ResourceMetadata,
)
from tests.ha_test_helpers import MockConfigEntry
from tests.test_precondition_428 import clock
from tests.test_x128_can_round import (
    CAN_READS,
    GATEWAY_ID,
    LATE,
    CanCloud,
    _client,
    _discover,
)

HEATER_POWER = "/heatSources/eHeater/powerElecActual"
FALLBACK = "/heatSources/fallbackOperation/status"


def _cloud_with_heater(fail_with: frozenset[str] = LATE) -> CanCloud:
    """The CAN plant; the heater power exists, the fallback status not."""
    cloud = CanCloud(fail_with=fail_with)
    cloud.tree[HEATER_POWER] = Resource(
        HEATER_POWER,
        value=1.5,
        has_value=True,
        metadata=ResourceMetadata(resource_type="floatValue", unit="kW"),
    )
    return cloud


def _coordinator_for(
    hass: HomeAssistant, cloud: CanCloud
) -> BoschBuderusDataUpdateCoordinator:
    entry = MockConfigEntry(domain=DOMAIN)
    entry.add_to_hass(hass)
    return BoschBuderusDataUpdateCoordinator(
        hass, _client(cloud), Gateway(GATEWAY_ID, device_type="icom"), entry
    )


async def test_the_discovery_names_the_late_reads_a_timeout_left_unread() -> None:
    report = DiscoveryDiagnostics()
    found = await _discover(_cloud_with_heater(), report)
    assert set(found) >= CAN_READS
    assert report.stop_reason == "complete"
    assert set(report.late_unread) == LATE
    # A discovery without a failure leaves nothing unread.
    clean = DiscoveryDiagnostics()
    await _discover(_cloud_with_heater(frozenset()), clean)
    assert clean.late_unread == ()
    # A new discovery starts without the old list.
    report.reset()
    assert report.late_unread == ()


async def test_late_reads_left_unread_are_searched_again_over_real_cycles(
    hass: HomeAssistant,
) -> None:
    cloud = _cloud_with_heater()
    coordinator = _coordinator_for(hass, cloud)
    with clock() as now:
        await coordinator.async_refresh()
        assert coordinator.last_update_success
        assert set(coordinator.resources) >= CAN_READS
        assert HEATER_POWER not in coordinator.resources
        recovery = coordinator.discovery_recovery
        assert recovery.state == "pending"
        assert set(recovery.missing) == LATE
        assert set(recovery.missing.values()) == {"timeout"}
        diagnostics = recovery.diagnostics(now.now)
        assert diagnostics["missing"] == 2
        assert diagnostics["next_attempt_in_seconds"] == RECOVERY_SCHEDULE[0]
        # The cloud answers again; the search runs after its first wait.
        cloud.fail_with.clear()
        searched = len(cloud.batches)
        now.now += RECOVERY_SCHEDULE[0]
        await coordinator.async_refresh()
        assert coordinator.last_update_success
        searches = cloud.batches[searched:]
        assert any(set(batch) >= LATE for batch in searches)
        # The heater power is found and shown; the fallback status, which
        # the cloud does not have, is not searched any more.
        assert HEATER_POWER in coordinator.resources
        assert coordinator.data[HEATER_POWER].available
        assert FALLBACK not in coordinator.resources
        assert recovery.missing == {}
        assert recovery.state == "recovered"
        # No further search; the heater power is read like every reading.
        after = len(cloud.batches)
        for _ in range(3):
            now.now += RECOVERY_SCHEDULE[-1]
            await coordinator.async_refresh()
        assert not any(FALLBACK in batch for batch in cloud.batches[after:])
        assert any(HEATER_POWER in batch for batch in cloud.batches[after:])
    await coordinator.async_shutdown()


async def test_a_late_read_without_an_answer_stays_searched(
    hass: HomeAssistant,
) -> None:
    cloud = _cloud_with_heater()
    coordinator = _coordinator_for(hass, cloud)
    with clock() as now:
        await coordinator.async_refresh()
        recovery = coordinator.discovery_recovery
        assert set(recovery.missing) == LATE
        # The search itself times out again: nothing is dropped.
        now.now += RECOVERY_SCHEDULE[0]
        await coordinator.async_refresh()
        assert coordinator.last_update_success
        assert set(recovery.missing) == LATE
        assert recovery.state == "pending"
    await coordinator.async_shutdown()


async def test_a_start_without_a_failed_late_round_plans_no_search(
    hass: HomeAssistant,
) -> None:
    cloud = _cloud_with_heater(frozenset())
    coordinator = _coordinator_for(hass, cloud)
    with clock():
        await coordinator.async_refresh()
        assert HEATER_POWER in coordinator.resources
        assert coordinator.discovery_recovery.state == "none"
        assert coordinator.discovery_recovery.missing == {}
    await coordinator.async_shutdown()
