"""The device actions take devices, from their field or from a target.

The dialog offers the field ``device_id`` with a device selector. A call
from YAML or an older automation may still name the devices as its target;
Home Assistant then puts them into the data as well. Areas, floors and labels
given as a target are refused with a message in the user's language before
anything is read or sent, instead of a message about the form of the call.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
import yaml
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError

from custom_components.bosch_buderus_heating import (
    can_holiday_action,
    gateway_clock_action,
    wallbox_charge_log_action,
)
from custom_components.bosch_buderus_heating.const import DOMAIN

COMPONENT = Path(__file__).parent.parent / "custom_components" / DOMAIN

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


async def _call(
    hass: HomeAssistant, action: str, data: dict, target: dict | None = None
) -> None:
    module, fields, _ = ACTIONS[action]
    if not hass.services.has_service(DOMAIN, action):
        module.async_setup_actions(hass)
    response = action == wallbox_charge_log_action.SERVICE_GET_WALLBOX_CHARGE_LOG
    await hass.services.async_call(
        DOMAIN,
        action,
        {**fields, **data},
        blocking=True,
        target=target,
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


@pytest.mark.parametrize("action", sorted(ACTIONS))
@pytest.mark.parametrize(
    ("data", "target"),
    [
        ({"device_id": "no-such-device"}, None),
        ({"device_id": ["no-such-device"]}, None),
        ({}, {"device_id": "no-such-device"}),
        ({}, {"device_id": ["no-such-device"]}),
    ],
    ids=["field", "field_list", "target", "target_list"],
)
async def test_the_device_reaches_the_action_from_the_field_and_a_target(
    hass: HomeAssistant, action: str, data: dict, target: dict | None
) -> None:
    """The dialog sends the field; YAML and older automations a target."""
    with pytest.raises(ServiceValidationError) as caught:
        await _call(hass, action, data, target)
    assert caught.value.translation_key == ACTIONS[action][2]


def test_no_action_filters_devices_on_its_target() -> None:
    """Home Assistant refuses device filters on a target (hassfest)."""
    services = yaml.safe_load((COMPONENT / "services.yaml").read_text("utf-8"))
    for name, action in services.items():
        assert "device" not in (action.get("target") or {}), name


@pytest.mark.parametrize("action", sorted(ACTIONS))
def test_the_device_field_offers_the_devices_of_the_integration(action: str) -> None:
    services = yaml.safe_load((COMPONENT / "services.yaml").read_text("utf-8"))
    assert "target" not in services[action]
    fields = services[action]["fields"]
    assert next(iter(fields)) == "device_id"
    assert fields["device_id"] == {
        "required": True,
        "selector": {"device": {"integration": DOMAIN, "multiple": True}},
    }
    paths = [
        COMPONENT / "strings.json",
        *sorted((COMPONENT / "translations").glob("*.json")),
    ]
    assert len(paths) == 20
    for path in paths:
        name = path.name
        texts = json.loads(path.read_text("utf-8"))["services"][action]["fields"]
        assert next(iter(texts)) == "device_id", name
        assert texts["device_id"]["name"], name
        assert texts["device_id"]["description"], name
