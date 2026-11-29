"""Actions with several targets check every target before the first change
(X101): no partial execution when one target cannot take the change."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import pytest
from homeassistant.exceptions import ServiceValidationError

from custom_components.bosch_buderus_heating import (
    can_holiday_action,
    gateway_clock_action,
    rrc_boost_action,
)
from custom_components.bosch_buderus_heating.const import DOMAIN
from custom_components.bosch_buderus_heating.rrc_absence_entities import (
    RrcBoostSwitch,
)


def _refusal(key: str) -> ServiceValidationError:
    return ServiceValidationError(translation_domain=DOMAIN, translation_key=key)


def _call(**data):
    return SimpleNamespace(hass=Mock(), data={"device_id": ["one", "two"], **data})


async def test_a_can_bus_holiday_checks_every_device_first() -> None:
    first, second = Mock(name="first"), Mock(name="second")

    def writable(coordinator, circuit):
        if coordinator is second:
            raise _refusal("legacy_bus_holiday_not_supported")
        return ("/period", "/switch")

    module = can_holiday_action
    with (
        patch.object(module, "_coordinator", side_effect=[first, second]),
        patch.object(module, "refuse_without_cloud"),
        patch.object(module, "cloud_down_error", return_value=None),
        patch.object(module, "_writable_paths", side_effect=writable),
        patch.object(module, "async_set_holiday", AsyncMock()) as change,
        pytest.raises(ServiceValidationError) as refused,
    ):
        await module.async_set_can_bus_holiday(
            _call(circuit="hc1", active=False)
        )
    assert refused.value.translation_key == "legacy_bus_holiday_not_supported"
    change.assert_not_awaited()


async def test_a_can_bus_holiday_checks_the_dates_before_any_device() -> None:
    first, second = Mock(name="first"), Mock(name="second")
    module = can_holiday_action
    with (
        patch.object(module, "_coordinator", side_effect=[first, second]),
        patch.object(module, "refuse_without_cloud"),
        patch.object(module, "cloud_down_error", return_value=None),
        patch.object(module, "_writable_paths", return_value=("/p", "/s")),
        patch.object(module, "async_set_holiday", AsyncMock()) as change,
        pytest.raises(ServiceValidationError) as refused,
    ):
        await module.async_set_can_bus_holiday(_call(circuit="hc1", active=True))
    assert refused.value.translation_key == "legacy_bus_holiday_dates_required"
    change.assert_not_awaited()


async def test_the_gateway_clock_checks_every_device_first() -> None:
    first, second = Mock(name="first"), Mock(name="second")

    def clock(coordinator):
        if coordinator is second:
            raise _refusal("gateway_clock_not_writable")
        return Mock()

    module = gateway_clock_action
    with (
        patch.object(module, "_coordinator", side_effect=[first, second]),
        patch.object(module, "refuse_without_cloud"),
        patch.object(module, "cloud_down_error", return_value=None),
        patch.object(module, "_zone", return_value=None),
        patch.object(module, "_clock", side_effect=clock),
        patch.object(module, "_async_set_one", AsyncMock()) as change,
        pytest.raises(ServiceValidationError) as refused,
    ):
        await module.async_set_gateway_clock(
            _call(validate_only=False, confirm=True)
        )
    assert refused.value.translation_key == "gateway_clock_not_writable"
    change.assert_not_awaited()


async def test_the_gateway_clock_needs_the_confirmation_before_any_device() -> None:
    module = gateway_clock_action
    with (
        patch.object(module, "_coordinator", side_effect=[Mock(), Mock()]),
        patch.object(module, "refuse_without_cloud"),
        patch.object(module, "cloud_down_error", return_value=None),
        patch.object(module, "_zone", return_value=None),
        patch.object(module, "_clock", return_value=Mock()),
        patch.object(module, "_async_set_one", AsyncMock()) as change,
        pytest.raises(ServiceValidationError) as refused,
    ):
        await module.async_set_gateway_clock(
            _call(validate_only=False, confirm=False)
        )
    assert refused.value.translation_key == "gateway_clock_confirm_required"
    change.assert_not_awaited()


async def test_a_room_boost_checks_the_rooms_of_every_controller_first() -> None:
    first = Mock(spec=RrcBoostSwitch, entity_id="switch.first")
    second = Mock(spec=RrcBoostSwitch, entity_id="switch.second")
    first.async_start_rooms = AsyncMock(return_value={})
    second.async_start_rooms = AsyncMock(return_value={})

    def rooms(hass, switch, entity_ids):
        if switch is second:
            raise _refusal("rrc_boost_not_a_zone")
        return {1: "climate.room"}

    call = SimpleNamespace(
        data={
            "zones": ["climate.room"],
            "validate_only": False,
            "temperature": None,
            "duration": None,
        }
    )
    with (
        patch.object(rrc_boost_action, "_zone_ids", side_effect=rooms),
        pytest.raises(ServiceValidationError) as refused,
    ):
        await rrc_boost_action.async_start_room_boost([first, second], call)
    assert refused.value.translation_key == "rrc_boost_not_a_zone"
    first.async_start_rooms.assert_not_awaited()
