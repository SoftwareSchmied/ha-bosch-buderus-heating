"""The two firmware controls of a cloud gateway (R-36, R-38).

Every answer is synthetic and follows the shape of the cloud's firmware
update list. The switch of the automatic updates sends one request to the
update service and reads the list again until it shows the change; the
button starts an offered update with exactly one request and never repeats
it.
"""

from __future__ import annotations

from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from homeassistant.const import EntityCategory, Platform
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import entity_registry as er

from custom_components.bosch_buderus_heating import firmware_controls as module
from custom_components.bosch_buderus_heating.const import DOMAIN
from custom_components.bosch_buderus_heating.firmware_controls import (
    AUTO_UPDATE_READ_BACK_DELAYS,
    TRIGGER_PATH,
    FirmwareAutoUpdateSwitch,
    GatewayUpdateButton,
    auto_update_changeable,
    track_firmware_controls,
    update_offered,
)
from custom_components.bosch_buderus_heating.firmware_updates import (
    READ_INTERVAL,
    firmware_update_tracker,
)
from custom_components.bosch_buderus_heating.pointt import (
    AuthenticationError,
    PointTClient,
)
from custom_components.bosch_buderus_heating.pointt.firmware_updates import (
    parse_firmware_updates,
)
from custom_components.bosch_buderus_heating.pointt.metrics import request_category
from tests.helpers.write_contract import (
    TIMEOUT,
    UNREADABLE,
    ContractGateway,
    contract_coordinator,
    write_error,
)

GW = "synthetic-gateway"


def listed(*, enabled=True, changeable=True, state=None, version="2.0.0"):
    item = {
        "gatewayId": GW,
        "currentVersion": {"version": "1.5.2", "state": "NONE"},
        "autoUpdateInformation": {"enabled": enabled, "changeable": changeable},
    }
    if state is not None:
        item["updateInformation"] = {"version": version, "state": state}
    return parse_firmware_updates([item], GW)


class Cloud:
    """The coordinator on the contract gateway with a firmware update list."""

    def __init__(self, hass, *answers):
        self.gateway = ContractGateway()
        self.coordinator = contract_coordinator(hass, self.gateway, device_type="K40")
        # The tracker reads only while the coordinator polls.
        self.coordinator.update_interval = timedelta(seconds=60)
        self.answers = list(answers)
        self.client = self.gateway.client
        self.client.get_firmware_updates = AsyncMock(side_effect=self._answer)
        self.client.post_firmware_auto_update = AsyncMock(return_value=None)
        self.tracker = firmware_update_tracker(self.coordinator)

    async def _answer(self, gateway_id):
        assert gateway_id == GW
        return self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]

    async def shown(self):
        await self.tracker.async_read()
        return self.tracker.shown()

    def switch(self, hass):
        entity = FirmwareAutoUpdateSwitch(self.coordinator, self.tracker)
        entity.hass = hass
        return entity

    def button(self, hass):
        entity = GatewayUpdateButton(self.coordinator, self.tracker)
        entity.hass = hass
        return entity

    @property
    def reads(self):
        return self.client.get_firmware_updates.await_count


# --- the rules -----------------------------------------------------------------


def test_the_rules_of_both_controls():
    assert auto_update_changeable(listed())
    assert not auto_update_changeable(listed(changeable=False))
    assert not auto_update_changeable(None)
    unknown = parse_firmware_updates(
        [{"gatewayId": GW, "autoUpdateInformation": {"changeable": True}}], GW
    )
    assert not auto_update_changeable(unknown)
    assert update_offered(listed(state="WAITING")) == "2.0.0"
    assert update_offered(listed(state="DENIED")) == "2.0.0"
    assert update_offered(listed(state="APPROVED")) is None  # being installed
    assert update_offered(listed(state="NONE")) is None
    assert update_offered(listed(state="WAITING", version="1.5.2")) is None
    assert update_offered(listed()) is None
    assert update_offered(None) is None


def test_both_controls_are_disabled_configuration():
    for description in (module.AUTO_UPDATE_DESCRIPTION, module.TRIGGER_DESCRIPTION):
        assert description.entity_registry_enabled_default is False
        assert description.entity_category is EntityCategory.CONFIG
    assert module.AUTO_UPDATE_DESCRIPTION.translation_key == "firmware_auto_update"
    assert module.TRIGGER_DESCRIPTION.translation_key == "gateway_update_start"


async def test_the_request_of_the_update_service(hass):
    client = PointTClient.__new__(PointTClient)
    client._request = AsyncMock(return_value=[{"gatewayId": GW, "success": True}])
    client._encode_gateway = lambda gateway_id: gateway_id
    answer = await client.post_firmware_auto_update(f" {GW} ", False)
    assert answer == [{"gatewayId": GW, "success": True}]
    client._request.assert_awaited_once_with(
        "POST",
        "firmwareUpdates/autoConfirmation",
        json_body=[{"enabled": False, "gatewayId": GW}],
        retryable=False,
    )
    with pytest.raises(ValueError):
        await client.post_firmware_auto_update(GW, "false")  # type: ignore[arg-type]
    assert client._request.await_count == 1
    assert request_category("firmwareUpdates/autoConfirmation") == "firmware_updates"


# --- R-36: the automatic updates -------------------------------------------------


async def test_switching_sends_one_request_and_reads_the_list_again(hass):
    cloud = Cloud(hass, listed(enabled=True), listed(enabled=False))
    await cloud.shown()
    entity = cloud.switch(hass)
    assert entity.unique_id == f"{GW}:firmware_auto_update"
    assert entity.available
    assert entity.is_on is True
    await entity.async_turn_off()
    cloud.client.post_firmware_auto_update.assert_awaited_once_with(GW, False)
    assert cloud.gateway.sleeps == [AUTO_UPDATE_READ_BACK_DELAYS[0]]
    assert cloud.reads == 2
    assert entity.is_on is False
    # Already off: nothing is sent.
    await entity.async_turn_off()
    assert cloud.client.post_firmware_auto_update.await_count == 1
    # Never through the gateway resource.
    assert cloud.gateway.sent == []


async def test_a_late_list_is_read_up_to_three_times(hass):
    cloud = Cloud(
        hass,
        listed(enabled=False),
        listed(enabled=False),
        listed(enabled=False),
        listed(enabled=True),
    )
    await cloud.shown()
    await cloud.switch(hass).async_turn_on()
    assert cloud.gateway.sleeps == list(AUTO_UPDATE_READ_BACK_DELAYS)
    assert cloud.client.post_firmware_auto_update.await_count == 1


async def test_a_list_that_never_shows_the_change_is_not_confirmed(hass):
    cloud = Cloud(hass, listed(enabled=False))
    await cloud.shown()
    with pytest.raises(HomeAssistantError) as caught:
        await cloud.switch(hass).async_turn_on()
    assert caught.value.translation_key == "write_not_confirmed"
    assert cloud.client.post_firmware_auto_update.await_count == 1
    assert cloud.reads == 1 + len(AUTO_UPDATE_READ_BACK_DELAYS)


async def test_a_list_that_fails_after_switching_is_not_confirmed(hass):
    cloud = Cloud(hass, listed(enabled=False))
    await cloud.shown()
    cloud.client.get_firmware_updates.side_effect = write_error(503)
    with pytest.raises(HomeAssistantError) as caught:
        await cloud.switch(hass).async_turn_on()
    assert caught.value.translation_key == "write_not_confirmed"
    assert cloud.client.post_firmware_auto_update.await_count == 1


@pytest.mark.parametrize(
    ("failure", "key"),
    [
        (400, "write_refused"),
        (403, "write_refused"),
        (404, "write_refused"),
        (412, "write_refused_precondition"),
        (429, "write_rate_limited"),
        ("auth", "write_authentication_failed"),
    ],
)
async def test_a_refused_switch_reads_nothing_and_sends_nothing_more(
    hass, failure, key
):
    cloud = Cloud(hass, listed(enabled=False), listed(enabled=True))
    await cloud.shown()
    cloud.client.post_firmware_auto_update.side_effect = (
        AuthenticationError("signed out")
        if failure == "auth"
        else write_error(failure, "firmwareUpdates/autoConfirmation")
    )
    with pytest.raises(HomeAssistantError) as caught:
        await cloud.switch(hass).async_turn_on()
    assert caught.value.translation_key == key
    assert cloud.client.post_firmware_auto_update.await_count == 1
    assert cloud.reads == 1
    assert cloud.gateway.sleeps == []


@pytest.mark.parametrize("failure", [TIMEOUT, UNREADABLE, 408, 500, 503])
@pytest.mark.parametrize("applied", [True, False])
async def test_an_open_outcome_is_decided_by_reading(hass, failure, applied):
    after = listed(enabled=True) if applied else listed(enabled=False)
    cloud = Cloud(hass, listed(enabled=False), after)
    await cloud.shown()
    cloud.client.post_firmware_auto_update.side_effect = write_error(failure)
    if applied:
        await cloud.switch(hass).async_turn_on()
    else:
        with pytest.raises(HomeAssistantError) as caught:
            await cloud.switch(hass).async_turn_on()
        assert caught.value.translation_key == "write_not_confirmed"
    assert cloud.client.post_firmware_auto_update.await_count == 1


async def test_an_answer_naming_the_gateway_as_not_switched_is_a_refusal(hass):
    cloud = Cloud(hass, listed(enabled=False))
    await cloud.shown()
    cloud.client.post_firmware_auto_update.return_value = [
        {"gatewayId": "another", "success": True},
        {"gatewayId": GW, "success": False},
    ]
    with pytest.raises(HomeAssistantError) as caught:
        await cloud.switch(hass).async_turn_on()
    assert caught.value.translation_key == "write_refused"
    assert cloud.reads == 1
    # A success or an answer of another shape is confirmed by reading.
    for answer in ([{"gatewayId": GW, "success": True}], {"x": 1}, ["x"]):
        assert not module._answer_refused(answer, GW)


async def test_a_setting_that_cannot_be_changed_sends_nothing(hass):
    cloud = Cloud(hass, listed(changeable=False))
    await cloud.shown()
    entity = cloud.switch(hass)
    assert not entity.available
    with pytest.raises(ServiceValidationError):
        await entity.async_turn_off()
    assert cloud.client.post_firmware_auto_update.await_count == 0


async def test_nothing_is_sent_while_the_cloud_cannot_be_used(hass):
    cloud = Cloud(hass, listed(enabled=False), listed(state="WAITING"))
    await cloud.shown()
    with (
        patch.object(
            type(cloud.coordinator),
            "control_status",
            return_value=("rate_limited", None),
        ),
        pytest.raises(HomeAssistantError),
    ):
        await cloud.switch(hass).async_turn_on()
    assert cloud.client.post_firmware_auto_update.await_count == 0


async def test_a_control_follows_the_list_while_it_is_shown(hass):
    cloud = Cloud(hass, listed(enabled=True), listed(enabled=False))
    await cloud.shown()
    entity = cloud.switch(hass)
    entity.entity_id = "switch.synthetic_automatic_updates"
    assert entity.device_info is not None
    with patch.object(entity, "async_write_ha_state") as written:
        await entity.async_added_to_hass()
        await cloud.shown()
        written.assert_called()
    assert entity.is_on is False
    await entity.async_remove()


# --- R-38: starting an offered update ---------------------------------------------


async def test_the_button_is_available_only_while_an_update_is_offered(hass):
    cloud = Cloud(hass, listed(), listed(state="WAITING"), listed(state="APPROVED"))
    entity = cloud.button(hass)
    assert entity.unique_id == f"{GW}:gateway_update_start"
    assert not entity.available  # nothing read yet
    await cloud.shown()
    assert not entity.available
    with pytest.raises(ServiceValidationError):
        await entity.async_press()
    await cloud.shown()
    assert entity.available
    await cloud.shown()
    assert not entity.available  # being installed
    assert cloud.gateway.sent == []


async def test_one_press_sends_one_request_and_never_repeats_it(hass):
    cloud = Cloud(hass, listed(state="WAITING"))
    await cloud.shown()
    entity = cloud.button(hass)
    await entity.async_press()
    assert [(item.method, item.path, item.value) for item in cloud.gateway.sent] == [
        ("PUT", TRIGGER_PATH, "true")
    ]
    assert cloud.reads == 2  # the list is read once afterwards
    # The same offer cannot be started again before the next regular read.
    assert not entity.available
    with pytest.raises(ServiceValidationError):
        await entity.async_press()
    assert cloud.gateway.write_count() == 1
    sent_at = entity._sent[1]
    with patch.object(
        module, "monotonic", return_value=sent_at + READ_INTERVAL.total_seconds() + 1
    ):
        assert entity.available


@pytest.mark.parametrize(
    ("failure", "key"),
    [
        (403, "write_refused"),
        (404, "write_refused"),
        (409, "write_refused"),
        (429, "write_rate_limited"),
    ],
)
async def test_a_refused_start_is_reported(hass, failure, key):
    cloud = Cloud(hass, listed(state="DENIED"))
    await cloud.shown()
    entity = cloud.button(hass)
    cloud.gateway.fail_next_write(failure)
    with pytest.raises(HomeAssistantError) as caught:
        await entity.async_press()
    assert caught.value.translation_key == key
    assert cloud.gateway.write_count() == 1
    assert cloud.reads == 1
    # Nothing started: a new press is possible, nothing is sent by itself.
    assert entity.available


@pytest.mark.parametrize("failure", [TIMEOUT, 408, 500])
async def test_a_start_without_an_answer_is_never_repeated(hass, failure):
    cloud = Cloud(hass, listed(state="WAITING"))
    await cloud.shown()
    entity = cloud.button(hass)
    cloud.gateway.fail_next_write(failure)
    with pytest.raises(HomeAssistantError) as caught:
        await entity.async_press()
    assert caught.value.translation_key == "write_not_confirmed"
    assert cloud.gateway.write_count() == 1
    assert not entity.available  # it may have started


async def test_an_unreadable_answer_counts_as_accepted(hass):
    cloud = Cloud(hass, listed(state="WAITING"))
    await cloud.shown()
    entity = cloud.button(hass)
    cloud.gateway.fail_next_write(UNREADABLE)
    await entity.async_press()
    assert cloud.gateway.write_count() == 1
    assert not entity.available


# --- adding the controls --------------------------------------------------------


def _entry():
    unloads = []
    return SimpleNamespace(async_on_unload=unloads.append, unloads=unloads)


@pytest.mark.parametrize(
    ("platform", "first", "added_after"),
    [
        (Platform.SWITCH, listed(changeable=False), listed()),
        (Platform.BUTTON, None, listed()),
    ],
)
async def test_a_control_is_added_with_the_first_answer_that_allows_it(
    hass, platform, first, added_after
):
    cloud = Cloud(hass, first, added_after)
    entry = _entry()
    added = []
    track_firmware_controls(entry, cloud.coordinator, added.extend, platform)
    assert added == []
    await cloud.shown()  # not listed, or not changeable
    assert added == []
    await cloud.shown()
    assert len(added) == 1
    await cloud.shown()
    assert len(added) == 1  # never twice
    for unload in entry.unloads:
        unload()


@pytest.mark.parametrize(
    ("platform", "key"),
    [
        (Platform.SWITCH, "firmware_auto_update"),
        (Platform.BUTTON, "gateway_update_start"),
    ],
)
async def test_a_control_known_from_before_is_added_at_once(hass, platform, key):
    cloud = Cloud(hass, listed())
    er.async_get(hass).async_get_or_create(platform, DOMAIN, f"{GW}:{key}")
    entry = _entry()
    added = []
    track_firmware_controls(entry, cloud.coordinator, added.extend, platform)
    assert len(added) == 1
    for unload in entry.unloads:
        unload()
