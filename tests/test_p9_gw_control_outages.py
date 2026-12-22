"""The gateway controls of package P9 gateway during a cloud outage (R-34,
R-36, R-38), through real coordinator cycles.

The switch of the automatic firmware updates, the button that starts an
offered update and the selection of the gateway's time zone run on the real
coordinator over the fake gateway of the write contract. Its cycles fail
with server errors, time out or are paused by a rate limit with
Retry-After: a control is unavailable while the cloud cannot be used (it is
only held over a short blip), pressing, switching or choosing sends nothing
then, and every control is available and sends again once the cloud
answers. Every value is synthetic.
"""

from __future__ import annotations

from datetime import timedelta
from unittest.mock import AsyncMock, patch

import pytest
from freezegun.api import FrozenDateTimeFactory
from homeassistant.exceptions import HomeAssistantError

from custom_components.bosch_buderus_heating import gateway_time_zone, time_zone_names
from custom_components.bosch_buderus_heating.firmware_controls import (
    TRIGGER_PATH,
    FirmwareAutoUpdateSwitch,
    GatewayUpdateButton,
)
from custom_components.bosch_buderus_heating.firmware_updates import (
    firmware_update_tracker,
)
from custom_components.bosch_buderus_heating.gateway_time_zone import (
    GatewayTimeZoneSelect,
)
from custom_components.bosch_buderus_heating.pointt import RequestTimeout
from tests.helpers.write_contract import (
    ContractGateway,
    contract_coordinator,
    write_error,
)
from tests.test_p9_gw_firmware import listed
from tests.test_p9_gw_settings import zone

ZONE = gateway_time_zone.PATH


class Plant:
    """The real coordinator, the three controls and the firmware list."""

    def __init__(self, hass, freezer: FrozenDateTimeFactory) -> None:
        self.freezer = freezer
        self.gateway = ContractGateway(zone())
        self.client = self.gateway.client
        self.coordinator = contract_coordinator(hass, self.gateway, device_type="K40")
        self.coordinator._rebuild_poll_groups()
        # The firmware list is read only while the coordinator polls.
        self.coordinator.update_interval = timedelta(seconds=60)
        self.enabled = False
        self.client.get_firmware_updates = AsyncMock(side_effect=self._list)
        self.client.post_firmware_auto_update = AsyncMock(side_effect=self._switch)
        self.tracker = firmware_update_tracker(self.coordinator)
        self.switch = FirmwareAutoUpdateSwitch(self.coordinator, self.tracker)
        self.button = GatewayUpdateButton(self.coordinator, self.tracker)
        (description,) = gateway_time_zone.descriptions(self.coordinator.resources)
        self.select = GatewayTimeZoneSelect(self.coordinator, description)
        for entity in self.controls:
            entity.hass = hass

    @property
    def controls(self):
        return (self.switch, self.button, self.select)

    async def _list(self, _gateway_id):
        return listed(enabled=self.enabled, state="WAITING")

    async def _switch(self, _gateway_id, enabled):
        self.enabled = enabled

    async def minute(self) -> None:
        """One real coordinator cycle a minute later (only due readings)."""
        self.freezer.tick(timedelta(minutes=1))
        await self.coordinator.async_refresh()

    def fail(self, error: BaseException) -> None:
        self.client.get_resources_bulk.side_effect = error
        self.client.get_resource.side_effect = error

    def answer(self) -> None:
        self.client.get_resources_bulk.side_effect = self.gateway._bulk
        self.client.get_resource.side_effect = self.gateway._single

    def available(self) -> tuple[bool, ...]:
        return tuple(entity.available for entity in self.controls)

    def sent(self) -> int:
        return (
            self.gateway.write_count()
            + self.client.post_firmware_auto_update.await_count
        )

    async def nothing_is_sent(self) -> None:
        """Switching, pressing and choosing are refused as a cloud problem."""
        before = self.sent()
        for action in (
            self.switch.async_turn_on,
            self.button.async_press,
            lambda: self.select.async_select_option("Europe/Vienna"),
        ):
            with pytest.raises(HomeAssistantError) as caught:
                await action()
            assert str(caught.value.translation_key).startswith("command_cloud_")
        assert self.sent() == before

    async def outage_until_unavailable(self) -> None:
        """Cycles until the cloud is no longer held; nothing is sent in any
        of them, and the controls end unavailable."""
        for _ in range(30):
            await self.minute()
            if self.coordinator.control_status()[0] is not None:
                await self.nothing_is_sent()
            if not self.coordinator.last_update_success and not (
                self.coordinator.cloud_holding()
            ):
                break
        else:
            raise AssertionError("the cloud was never given up")
        assert self.available() == (False, False, False)
        await self.nothing_is_sent()

    async def recovers(self) -> None:
        """The cloud answers again: available, each control sends once."""
        self.answer()
        for _ in range(30):
            await self.minute()
            if self.coordinator.control_status() == (None, None):
                break
        assert self.available() == (True, True, True)
        before = self.gateway.write_count()
        await self.switch.async_turn_on()
        await self.button.async_press()
        await self.select.async_select_option("Europe/Vienna")
        self.client.post_firmware_auto_update.assert_awaited_once_with(
            self.gateway.gateway_id, True
        )
        assert [
            (item.method, item.path, item.value) for item in self.gateway.sent[before:]
        ] == [("PUT", TRIGGER_PATH, "true"), ("PUT", ZONE, "Europe/Vienna")]


@pytest.fixture(autouse=True)
def zone_names():
    with patch.object(
        time_zone_names, "_ZONE_NAMES", [("Europe/Berlin", "Europe/Vienna", "UTC")]
    ):
        yield


async def _plant(hass, freezer) -> Plant:
    plant = Plant(hass, freezer)
    await plant.tracker.async_read()
    await plant.minute()
    assert plant.available() == (True, True, True)
    return plant


@pytest.mark.parametrize(
    "error",
    [write_error(503), write_error(500), RequestTimeout("no answer")],
    ids=["503", "500", "timeout"],
)
async def test_the_controls_while_the_cloud_fails(
    hass, freezer: FrozenDateTimeFactory, error
):
    plant = await _plant(hass, freezer)
    plant.fail(error)
    await plant.outage_until_unavailable()
    await plant.recovers()
    await plant.coordinator.async_shutdown()


async def test_the_controls_during_a_rate_limit_pause(
    hass, freezer: FrozenDateTimeFactory
):
    plant = await _plant(hass, freezer)
    plant.fail(write_error(429, retry_after="900"))
    for _ in range(5):
        await plant.minute()
        if plant.coordinator.control_status()[0] is not None:
            break
    # The pause has begun: nothing is sent, even before the cycles give the
    # cloud up.
    assert plant.coordinator.control_status()[0] == "rate_limited"
    await plant.nothing_is_sent()
    # During the pause no cycle asks the cloud; the time zone is still
    # shown within its validity, the controls end unavailable all the same.
    plant.answer()
    reads = plant.client.get_resources_bulk.await_count
    await plant.outage_until_unavailable()
    assert plant.client.get_resources_bulk.await_count == reads
    assert plant.select.current_option == "Europe/Berlin"
    await plant.recovers()
    await plant.coordinator.async_shutdown()
