"""P17.5: the pool heating of an iCom gateway as a switch.

The switch appears only on an iCom gateway that reports /heatSources/poolStatus
as writable with exactly the values "on" and "off"; it is disabled by default.
A change is read fresh, sent once and read back on the iCom schedule. The
reading stays a sensor. Every value is synthetic.
"""

from __future__ import annotations

import pytest

from custom_components.bosch_buderus_heating.family_controls import (
    ICOM_POOL_STATUS_POLICY,
)
from custom_components.bosch_buderus_heating.icom_profile import ICOM_READ_BACK_DELAYS
from custom_components.bosch_buderus_heating.pointt import (
    Resource,
    ResourceMetadata,
    WriteNotConfirmed,
    WriteValidationError,
)
from custom_components.bosch_buderus_heating.select import build_select_descriptions
from custom_components.bosch_buderus_heating.sensor import build_sensor_descriptions
from custom_components.bosch_buderus_heating.switch import build_switch_descriptions
from custom_components.bosch_buderus_heating.write_policies import ControlContext
from custom_components.bosch_buderus_heating.writes import WriteRefused, assess_control
from tests.helpers.write_contract import (
    CONFIRMED,
    DEVIATING,
    TIMEOUT,
    ContractGateway,
    contract_coordinator,
)

POOL = "/heatSources/poolStatus"
ICOM = ControlContext(icom=True, family="icom")


def pool(
    value: str = "off",
    options: tuple[str, ...] = ("on", "off"),
    *,
    writable: bool = True,
    kind: str = "stringValue",
) -> Resource:
    return Resource(
        POOL,
        value=value,
        has_value=True,
        metadata=ResourceMetadata(
            resource_type=kind, writable=writable, allowed_values=options
        ),
    )


def switches(resource: Resource, context: ControlContext | None):
    return [
        item
        for item in build_switch_descriptions({resource.path: resource}, context)
        if item.resource_path == POOL
    ]


def test_an_icom_gateway_gets_an_enabled_switch():
    (switch,) = switches(pool(), ICOM)
    assert switch.write_policy is ICOM_POOL_STATUS_POLICY
    assert switch.translation_key == "icom_pool_status"
    # X67: enabled by default.
    assert switch.entity_registry_enabled_default is True
    assert switch.entity_category is None
    assert switch.icon == "mdi:pool"
    assert (switch.on_value, switch.off_value) == ("on", "off")
    assert switch.key == "heatSources:poolStatus"
    # No selection next to it.
    assert not [
        item
        for item in build_select_descriptions({POOL: pool()}, ICOM)
        if item.resource_path == POOL
    ]


@pytest.mark.parametrize(
    "resource",
    [
        pool(writable=False),
        pool(options=("on", "off", "auto")),
        pool(options=("on",), value="on"),
        pool(options=("true", "false"), value="true"),
        pool(options=()),
        pool(kind="floatValue"),
    ],
    ids=["read_only", "extra", "missing", "other", "no_list", "other_type"],
)
def test_no_switch_without_exactly_on_and_off(resource):
    assert switches(resource, ICOM) == []


@pytest.mark.parametrize(
    "context",
    [
        None,
        ControlContext(),
        ControlContext(bus="EMS2_0"),
        ControlContext(family="wddw2"),
        ControlContext(rrc_plant=True),
    ],
)
def test_no_switch_on_another_gateway(context):
    assert switches(pool(), context) == []
    assert assess_control(pool(), context).policy is None


def test_the_reading_stays_a_sensor():
    sensors = build_sensor_descriptions({POOL: pool()}, icom=True)
    assert [item.key for item in sensors if POOL.endswith(item.key.split(":")[-1])]


async def test_a_change_is_sent_once_and_read_back(hass):
    gateway = ContractGateway(pool())
    coordinator = contract_coordinator(hass, gateway, device_type="icom")
    gateway.read_back(CONFIRMED)
    confirmed = await coordinator.async_write_control(
        POOL, "on", ICOM_POOL_STATUS_POLICY
    )
    assert confirmed.value == "on"
    assert gateway.write_count("PUT", POOL) == 1
    assert gateway.sent[0].value == "on"
    # The iCom read-back schedule.
    assert set(gateway.sleeps) <= set(ICOM_READ_BACK_DELAYS)


async def test_a_refusal_sends_nothing_again(hass):
    gateway = ContractGateway(pool())
    coordinator = contract_coordinator(hass, gateway, device_type="icom")
    gateway.fail_next_write(403)
    with pytest.raises(WriteRefused):
        await coordinator.async_write_control(POOL, "on", ICOM_POOL_STATUS_POLICY)
    assert gateway.write_count() == 1
    assert gateway.read_back_count() == 0


async def test_a_value_that_does_not_show_is_not_confirmed(hass):
    gateway = ContractGateway(pool())
    coordinator = contract_coordinator(hass, gateway, device_type="icom")
    gateway.fail_next_write(TIMEOUT)
    gateway.read_back(DEVIATING)
    with pytest.raises(WriteNotConfirmed):
        await coordinator.async_write_control(POOL, "on", ICOM_POOL_STATUS_POLICY)
    assert gateway.write_count() == 1


async def test_another_gateway_cannot_write_it(hass):
    gateway = ContractGateway(pool())
    coordinator = contract_coordinator(hass, gateway, device_type="K40")
    with pytest.raises(WriteValidationError):
        await coordinator.async_write_control(POOL, "on", ICOM_POOL_STATUS_POLICY)
    assert gateway.write_count() == 0
