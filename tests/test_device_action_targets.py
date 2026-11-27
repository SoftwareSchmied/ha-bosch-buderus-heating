"""The device actions take devices as their target, also from the editor.

The action editor offers areas, floors and labels as targets, too. These
actions refuse them with a message in the user's language before anything is
read or sent, instead of a message about the form of the call.
"""

from __future__ import annotations

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError

from custom_components.bosch_buderus_heating import (
    can_holiday_action,
    gateway_clock_action,
    wallbox_charge_log_action,
)
from custom_components.bosch_buderus_heating.const import DOMAIN

ACTIONS = {
    gateway_clock_action.SERVICE_SET_GATEWAY_CLOCK: (
        gateway_clock_action,
        {"confirm": True},
        "gateway_clock_no_target",
    ),
    wallbox_charge_log_action.SERVICE_GET_WALLBOX_CHARGE_LOG: (
        wallbox_charge_log_action,
        {},
        "wallbox_charge_log_no_target",
    ),
    can_holiday_action.SERVICE_SET_CAN_BUS_HOLIDAY: (
        can_holiday_action,
        {"circuit": "hc1"},
        "legacy_bus_holiday_no_target",
    ),
}


async def _call(hass: HomeAssistant, action: str, target: dict) -> None:
    module, fields, _ = ACTIONS[action]
    if not hass.services.has_service(DOMAIN, action):
        module.async_setup_actions(hass)
    response = action == wallbox_charge_log_action.SERVICE_GET_WALLBOX_CHARGE_LOG
    await hass.services.async_call(
        DOMAIN,
        action,
        {**fields, **target},
        blocking=True,
        return_response=response,
    )


@pytest.mark.parametrize("action", sorted(ACTIONS))
@pytest.mark.parametrize(
    "target",
    [
        {"area_id": "living_room"},
        {"floor_id": "ground_floor"},
        {"label_id": ["heating"]},
        {"entity_id": "sensor.outdoor_temperature"},
        {"device_id": "device-1", "area_id": "living_room"},
        {},
    ],
    ids=["area", "floor", "label", "entity", "device_and_area", "none"],
)
async def test_a_target_other_than_devices_is_refused_clearly(
    hass: HomeAssistant, action: str, target: dict
) -> None:
    with pytest.raises(ServiceValidationError) as caught:
        await _call(hass, action, target)
    assert caught.value.translation_domain == DOMAIN
    assert caught.value.translation_key == "action_device_target_only"


@pytest.mark.parametrize("action", sorted(ACTIONS))
async def test_an_unknown_device_keeps_its_own_message(
    hass: HomeAssistant, action: str
) -> None:
    with pytest.raises(ServiceValidationError) as caught:
        await _call(hass, action, {"device_id": ["no-such-device"]})
    assert caught.value.translation_key == ACTIONS[action][2]
