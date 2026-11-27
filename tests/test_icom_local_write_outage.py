"""P16.2/P16c: the local way of an iCom gateway while its cloud cannot be used.

Each test lets the real coordinator run a cycle against a cloud that does not
answer, then changes a setting through the real write transaction and the
running local access against the simulated gateway (real HTTP and
encryption). The way is chosen as a managed source chooses it
(``icom_write.write_route``): a cloud known to be unusable is not tried, the
local access takes the change whatever "local values" says. The last tests
run a system without a cloud account through Home Assistant (P16b).
"""

import asyncio
from dataclasses import replace

import pytest
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError

from custom_components.bosch_buderus_heating import coordinator as coordinator_module
from custom_components.bosch_buderus_heating.control import (
    async_set_control,
    cloud_down_error,
)
from custom_components.bosch_buderus_heating.icom_write import write_route
from custom_components.bosch_buderus_heating.local_state import LocalCondition
from custom_components.bosch_buderus_heating.pointt.exceptions import (
    ServiceUnavailable,
    WriteNotConfirmed,
    WriteValidationError,
)
from tests.test_icom_local_plant import cycle, cycles_until, source_of, started
from tests.test_icom_local_plant_control import ECO, quick_read_back, set_eco
from tests.test_icom_local_write import (
    LEVEL,
    MODE,
    local_values,
    plant,
    policy,
    posts,
    ready,
    resource_of,
    set_local_values,
)
from tests.test_icom_source import fast, gateway, source, state, until

__all__ = ("fast", "gateway", "quick_read_back", "ready")
pytestmark = pytest.mark.usefixtures("enable_custom_integrations", "socket_enabled")


@pytest.fixture(autouse=True)
def outage_without_grace(monkeypatch):
    """One failed cycle stands for a longer outage here: the wait before the
    controls are read locally is tested in test_icom_control_reads."""
    monkeypatch.setattr(coordinator_module, "LOCAL_CONTROLS_OUTAGE_SECONDS", 0)


def cloud_requests(cloud) -> int:
    client = cloud.client
    return (
        client.get_resources_bulk.call_count
        + client.get_resource.call_count
        + len(cloud.sent)
    )


async def outage(hass, p, gateway, values=True):
    """The plant's coordinator after a cycle the cloud did not answer."""
    set_local_values(hass, p, values)
    await until(hass, lambda: local_values(p) is values)
    await until(hass, lambda: source(p).write_ready() is not None)
    coordinator, cloud = plant(hass, p, gateway)
    coordinator.write_route = lambda: write_route(
        p.runtime, p.target, cloud_down=coordinator.cloud_unavailable()
    )
    cloud.client.get_resources_bulk.side_effect = ServiceUnavailable(503)
    cloud.client.get_resource.side_effect = ServiceUnavailable(503)
    coordinator._rebuild_poll_groups()
    coordinator._next_update = {}
    await coordinator.async_refresh()
    # P16c.3: the controls' local reading this cycle started ends first.
    await until(hass, lambda: coordinator._local_controls_task is None)
    # Only the failed cycle counts here, not the protection pause it may open.
    coordinator._circuit_open_until = 0.0
    coordinator._cloud_backoff_until = 0.0
    assert not coordinator.last_update_success
    assert not coordinator.data[MODE].available
    assert not coordinator.data[LEVEL].available
    assert coordinator.cloud_down_reason() == "cloud_unreachable"
    return coordinator, cloud


def other_mode(gateway):
    document = gateway.documents[MODE]
    return next(item for item in document["allowedValues"] if item != document["value"])


# ------------------------------------------------- M1: the guards of a change


@pytest.mark.parametrize("values", [True, False])
async def test_a_guarded_change_takes_the_local_way_while_the_cloud_is_down(
    hass, gateway, ready, values
):
    coordinator, cloud = await outage(hass, ready, gateway, values)
    before = cloud_requests(cloud)
    await coordinator.async_write_control(
        LEVEL,
        62,
        policy(resource_of(gateway, LEVEL)),
        expected=(resource_of(gateway, MODE),),
    )
    assert posts(gateway) == [("POST", LEVEL, 62)]
    assert gateway.documents[LEVEL]["value"] == 62
    assert coordinator.last_write_route == "local"
    assert coordinator.data[LEVEL].resource.value == 62
    assert cloud_requests(cloud) == before
    assert source(ready).diagnostics()["local_writes"]["confirmed"] == 1


async def test_a_guard_changed_on_the_gateway_still_refuses_while_the_cloud_is_down(
    hass, gateway, ready
):
    coordinator, cloud = await outage(hass, ready, gateway)
    shown = resource_of(gateway, MODE)
    gateway.documents[MODE] = {**gateway.documents[MODE], "value": other_mode(gateway)}
    with pytest.raises(WriteValidationError):
        await coordinator.async_write_control(
            LEVEL, 62, policy(resource_of(gateway, LEVEL)), expected=(shown,)
        )
    assert posts(gateway) == [] and cloud.sent == []


async def test_a_guard_other_than_the_last_valid_reading_refuses_without_a_request(
    hass, gateway, ready
):
    coordinator, cloud = await outage(hass, ready, gateway)
    shown = replace(resource_of(gateway, MODE), value=other_mode(gateway))
    handled = len(gateway.handled)
    with pytest.raises(WriteValidationError):
        await coordinator.async_write_control(
            LEVEL, 62, policy(resource_of(gateway, LEVEL)), expected=(shown,)
        )
    assert len(gateway.handled) == handled
    assert posts(gateway) == [] and cloud.sent == []


async def test_without_either_way_the_cloud_s_reason_refuses_without_a_request(
    hass, gateway, ready
):
    # P16c: the cloud known down and the local access paused: nothing to take
    # the change, nothing is sent, and the cloud's reason is named.
    coordinator, cloud = await outage(hass, ready, gateway)
    gateway.hang = True
    await until(
        hass,
        lambda: (
            state(ready).condition
            in (LocalCondition.PAUSED, LocalCondition.UNAVAILABLE)
        ),
    )
    assert coordinator.writes_locally() is False
    handled = len(gateway.handled)
    with pytest.raises(HomeAssistantError) as raised:
        await async_set_control(
            coordinator,
            LEVEL,
            62,
            policy(resource_of(gateway, LEVEL)),
            expected=(resource_of(gateway, MODE),),
        )
    assert raised.value.translation_key == "command_cloud_unreachable"
    assert posts(gateway) == [] and cloud.sent == []
    assert len(gateway.handled) == handled
    gateway.hang = False
    gateway._released.set()


# --------------------------------------- M2: a local change and the cloud state


async def test_a_local_change_does_not_report_the_cloud_as_back(hass, gateway, ready):
    coordinator, cloud = await outage(hass, ready, gateway)
    before = cloud_requests(cloud)
    await coordinator.async_write_control(
        LEVEL, 62, policy(resource_of(gateway, LEVEL))
    )
    assert not coordinator.last_update_success
    assert coordinator.cloud_down_reason() == "cloud_unreachable"
    # P16c.3: the controls go on through the local access.
    assert coordinator.controls_local() is True
    assert coordinator.control_status()[0] is None
    # The next change takes the local way as well, never the cloud.
    await coordinator.async_write_control(
        LEVEL, 61, policy(resource_of(gateway, LEVEL))
    )
    assert posts(gateway) == [("POST", LEVEL, 62), ("POST", LEVEL, 61)]
    assert cloud_requests(cloud) == before
    assert not coordinator.last_update_success


async def test_a_setting_that_changed_on_the_gateway_is_shown_without_the_cloud(
    hass, gateway, ready
):
    coordinator, _cloud = await outage(hass, ready, gateway)
    shown = resource_of(gateway, LEVEL)
    gateway.documents[LEVEL] = {
        **gateway.documents[LEVEL],
        "value": shown.value + 2,
    }
    await coordinator.async_write_control(LEVEL, 62, policy(shown))
    assert posts(gateway) == [("POST", LEVEL, 62)]
    assert not coordinator.last_update_success
    assert coordinator.cloud_down_reason() == "cloud_unreachable"


async def test_an_unconfirmed_local_change_does_not_report_the_cloud_as_back(
    hass, gateway, ready
):
    coordinator, _cloud = await outage(hass, ready, gateway)
    gateway.ignore_writes = True
    with pytest.raises(WriteNotConfirmed):
        await coordinator.async_write_control(
            MODE, other_mode(gateway), policy(resource_of(gateway, MODE))
        )
    assert len(posts(gateway)) == 1
    assert not coordinator.last_update_success
    assert coordinator.cloud_down_reason() == "cloud_unreachable"


async def test_a_local_change_with_a_working_cloud_keeps_it_working(
    hass, gateway, ready
):
    coordinator, cloud = plant(hass, ready, gateway)
    await coordinator.async_write_control(
        LEVEL, 62, policy(resource_of(gateway, LEVEL))
    )
    assert coordinator.last_update_success
    assert coordinator.cloud_down_reason() is None
    assert posts(gateway) == [("POST", LEVEL, 62)] and cloud.sent == []


# ------------------------------------------- S1: what a local refusal says


async def test_a_local_refusal_is_not_reported_as_a_cloud_problem(hass, gateway, ready):
    coordinator, cloud = await outage(hass, ready, gateway)
    with pytest.raises(ServiceValidationError) as raised:
        await async_set_control(
            coordinator, LEVEL, 95, policy(resource_of(gateway, LEVEL))
        )
    assert raised.value.translation_key == "write_validation_failed"
    assert posts(gateway) == [] and cloud.sent == []


# ------------------------------------- a system without a cloud account (P16b)


@pytest.mark.usefixtures("fast")
async def test_a_system_without_a_cloud_names_its_local_access(hass, gateway):
    entry, view = await started(hass, gateway)
    access = source_of(entry)
    # Answers that cannot be decrypted: the access waits for new passwords.
    gateway.noise = True
    await cycles_until(hass, view, lambda: access.write_ready() is None)
    await until(
        hass,
        lambda: (
            entry.runtime_data.connections.local_state(access.binding_id).condition
            is LocalCondition.AUTH_REQUIRED
        ),
    )
    view._circuit_open_until = 0.0
    await cycle(hass, view)
    assert view.control_status()[0] == "auth_required"
    down = cloud_down_error(view)
    assert down is not None
    assert down.translation_key == "p16_local_write_failed"
    await hass.config_entries.async_unload(entry.entry_id)


@pytest.mark.usefixtures("fast", "quick_read_back")
async def test_a_change_goes_first_between_two_reads_of_a_cycle(hass, gateway):
    entry, view = await started(hass, gateway)
    gateway.delay = 0.03
    start = len(gateway.handled)
    view._next_update = {}
    polling = asyncio.create_task(view.async_refresh())
    for _ in range(1000):
        if len(gateway.handled) >= start + 3:
            break
        await asyncio.sleep(0.01)
    asked = len(gateway.handled)
    assert asked >= start + 3
    await set_eco(hass, entry, 18.5)
    sent = gateway.handled.index(("POST", ECO))
    # At most the reads that had started (a block has up to 30 paths), then
    # the change's own reading.
    others = [item for item in gateway.handled[asked:sent] if item != ("GET", ECO)]
    assert len(others) <= 2
    assert not polling.done()
    await polling
    assert view.last_update_success
    assert gateway.writes == [("POST", ECO, 18.5)]
    await hass.config_entries.async_unload(entry.entry_id)
