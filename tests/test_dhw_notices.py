"""Notices after confirmed hot water changes (P09.9).

The real coordinator and write service on the fake gateway of
``tests/helpers/write_contract.py``: a notice follows only a change that
was sent and confirmed, replaces the last one of its circuit and has an ID
without a gateway identifier. Every value is synthetic.
"""

from __future__ import annotations

import pytest
from homeassistant.components import persistent_notification as pn
from homeassistant.exceptions import HomeAssistantError

from custom_components.bosch_buderus_heating.control import async_set_control
from custom_components.bosch_buderus_heating.dhw_notices import (
    SCALD_LIMIT_C,
    scald_notification_id,
)
from custom_components.bosch_buderus_heating.pointt import Resource, ResourceMetadata
from custom_components.bosch_buderus_heating.rrc_contract_dhw import (
    LEVEL_HIGH_POLICY,
)
from custom_components.bosch_buderus_heating.writes import (
    DHW_CURRENT_SETPOINT_POLICY,
    DHW_LEVEL_POLICY,
    HEATING_CIRCUIT_TEMPORARY_SETPOINT_POLICY,
)
from tests.helpers.write_contract import (
    DEVIATING,
    GATEWAY_ID,
    ContractGateway,
    contract_coordinator,
)

SINGLE = "/dhwCircuits/dhw1/singleChargeSetpoint"
HIGH = "/dhwCircuits/dhw1/temperatureLevels/high"
SETPOINT = "/dhwCircuits/dhw1/currentSetpoint"


def number(path: str, value: float, unit: str = "C", lo=50, hi=70) -> Resource:
    return Resource(
        path,
        value=value,
        has_value=True,
        metadata=ResourceMetadata(
            resource_type="floatValue",
            unit=unit,
            minimum=lo,
            maximum=hi,
            writable=True,
        ),
    )


def notices(hass) -> dict[str, dict]:
    return {
        key: dict(value)
        for key, value in pn._async_get_or_create_notifications(hass).items()  # type: ignore[attr-defined]
    }


def scald(hass, coordinator, circuit: str = "dhw1") -> dict | None:
    return notices(hass).get(
        scald_notification_id(coordinator.config_entry.entry_id, circuit)
    )


async def test_a_confirmed_value_above_60_shows_one_notice(hass) -> None:
    gateway = ContractGateway(number(SINGLE, 60))
    coordinator = contract_coordinator(hass, gateway)
    await async_set_control(coordinator, SINGLE, 70, DHW_LEVEL_POLICY)
    shown = scald(hass, coordinator)
    assert shown is not None
    assert shown["title"] == "Risk of scalding"
    assert "70 °C" in shown["message"]
    assert len(notices(hass)) == 1
    # A second value above 60 replaces it; 60 itself shows nothing new.
    await async_set_control(coordinator, SINGLE, 65, DHW_LEVEL_POLICY)
    assert len(notices(hass)) == 1
    assert "65 °C" in scald(hass, coordinator)["message"]
    pn.async_dismiss(
        hass, scald_notification_id(coordinator.config_entry.entry_id, "dhw1")
    )
    await async_set_control(coordinator, SINGLE, SCALD_LIMIT_C, DHW_LEVEL_POLICY)
    assert not notices(hass)


async def test_the_notice_follows_the_language(hass) -> None:
    hass.config.language = "de"
    gateway = ContractGateway(number(SINGLE, 60))
    coordinator = contract_coordinator(hass, gateway)
    await async_set_control(coordinator, SINGLE, 70, DHW_LEVEL_POLICY)
    shown = scald(hass, coordinator)
    assert shown["title"] == "Verbrühungsgefahr"
    assert "70 °C" in shown["message"]


async def test_a_value_in_fahrenheit_counts_in_celsius(hass) -> None:
    gateway = ContractGateway(number(SINGLE, 140, "F", 122, 158))
    coordinator = contract_coordinator(hass, gateway)
    await async_set_control(coordinator, SINGLE, 140, DHW_LEVEL_POLICY)
    assert scald(hass, coordinator) is None
    await async_set_control(coordinator, SINGLE, 149, DHW_LEVEL_POLICY)
    assert "65 °C" in scald(hass, coordinator)["message"]


async def test_the_water_heater_level_and_the_setpoint_count(hass) -> None:
    gateway = ContractGateway(number(HIGH, 55), number(SETPOINT, 55))
    coordinator = contract_coordinator(hass, gateway)
    await async_set_control(coordinator, HIGH, 65, DHW_LEVEL_POLICY)
    assert scald(hass, coordinator) is not None
    pn.async_dismiss(
        hass, scald_notification_id(coordinator.config_entry.entry_id, "dhw1")
    )
    await async_set_control(coordinator, SETPOINT, 66, DHW_CURRENT_SETPOINT_POLICY)
    assert "66 °C" in scald(hass, coordinator)["message"]
    pn.async_dismiss(
        hass, scald_notification_id(coordinator.config_entry.entry_id, "dhw1")
    )
    # A reset (-1) confirmed by a setpoint above 60 is no new value.
    gateway.read_back(DEVIATING, value=65)
    await async_set_control(coordinator, SETPOINT, -1, DHW_CURRENT_SETPOINT_POLICY)
    assert not notices(hass)


async def test_no_notice_without_a_confirmed_write(hass) -> None:
    gateway = ContractGateway(number(SINGLE, 60))
    coordinator = contract_coordinator(hass, gateway)
    # Not confirmed: the gateway keeps the old value.
    gateway.read_back(DEVIATING)
    with pytest.raises(HomeAssistantError):
        await async_set_control(coordinator, SINGLE, 70, DHW_LEVEL_POLICY)
    assert gateway.write_count() == 1
    assert not notices(hass)
    # Refused before sending (outside the limits) or by the gateway.
    gateway.read_back("shown")
    with pytest.raises(HomeAssistantError):
        await async_set_control(coordinator, SINGLE, 75, DHW_LEVEL_POLICY)
    gateway.fail_next_write(409)
    with pytest.raises(HomeAssistantError):
        await async_set_control(coordinator, SINGLE, 68, DHW_LEVEL_POLICY)
    assert not notices(hass)


async def test_a_reading_above_60_alone_shows_nothing(hass) -> None:
    gateway = ContractGateway(number(SINGLE, 70))
    coordinator = contract_coordinator(hass, gateway)
    await coordinator.async_refresh()
    assert coordinator.data[SINGLE].resource.value == 70
    assert not notices(hass)


async def test_a_heating_setpoint_is_no_hot_water_temperature(hass) -> None:
    temporary = Resource(
        "/heatingCircuits/hc1/temporaryRoomSetpoint",
        value=20,
        has_value=True,
        metadata=ResourceMetadata(
            resource_type="floatValue",
            unit="C",
            minimum=5,
            maximum=70,
            writable=True,
        ),
    )
    gateway = ContractGateway(temporary)
    coordinator = contract_coordinator(hass, gateway)
    await coordinator.async_write_control(
        temporary.path, 65, HEATING_CIRCUIT_TEMPORARY_SETPOINT_POLICY
    )
    assert gateway.write_count() == 1
    assert not notices(hass)


async def test_the_room_controller_hot_water_temperature_counts(hass) -> None:
    high = Resource(
        HIGH,
        value=50,
        has_value=True,
        metadata=ResourceMetadata(
            resource_type="floatValue",
            unit="C",
            minimum=10,
            maximum=70,
            writable=True,
            used=True,
            available=True,
        ),
    )
    gateway = ContractGateway(high)
    coordinator = contract_coordinator(hass, gateway, device_type="rrc2")
    await async_set_control(coordinator, HIGH, 62, LEVEL_HIGH_POLICY)
    assert "62 °C" in scald(hass, coordinator)["message"]


def test_the_ids_hold_no_gateway_identifier() -> None:
    identifier = scald_notification_id("entry-id", "dhw2")
    assert GATEWAY_ID not in identifier
    assert identifier.endswith("_entry-id_dhw2")


@pytest.mark.parametrize(
    ("path", "watched"),
    [
        ("/dhwCircuits/dhw1/temperatureLevels/high", True),
        ("/dhwCircuits/dhw2/temperatureLevels/low", True),
        ("/dhwCircuits/dhw1/temperatureLevels/eco", True),
        ("/dhwCircuits/dhw1/singleChargeSetpoint", True),
        ("/dhwCircuits/dhw1/currentSetpoint", True),
        ("/dhwCircuits/dhw1/temperatureLevels/off", False),
        ("/dhwCircuits/dhw1/chargeDuration", False),
        ("/heatingCircuits/hc1/temporaryRoomSetpoint", False),
        ("/heatingCircuits/hc1/temperatureLevels/high", False),
    ],
)
def test_only_hot_water_temperatures_are_watched(path: str, watched: bool) -> None:
    from custom_components.bosch_buderus_heating.dhw_notices import _SCALD_PATH

    assert (_SCALD_PATH.fullmatch(path) is not None) is watched
