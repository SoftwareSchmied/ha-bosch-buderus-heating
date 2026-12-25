"""P09.2: the extra hot water duration in full hours, in real writes.

From a shortest duration of one hour on (the K40: 60 to 2880 minutes) and on
a system with the controller HMI800 HP Light, a duration is written only in
full hours; a value off them is refused before anything is sent. Other
systems keep 15-minute steps. Every value is synthetic.
"""

from __future__ import annotations

from datetime import UTC, datetime

import pytest
from homeassistant.exceptions import ServiceValidationError

from custom_components.bosch_buderus_heating.control import async_set_control
from custom_components.bosch_buderus_heating.controls_flow import _refusal_error
from custom_components.bosch_buderus_heating.coordinator import ResourceSnapshot
from custom_components.bosch_buderus_heating.pointt import Resource, ResourceMetadata
from custom_components.bosch_buderus_heating.pointt.parsers import parse_resource
from custom_components.bosch_buderus_heating.writes import (
    CHARGE_DURATION_POLICY,
    ContractRejected,
    assess_control,
)
from tests.helpers.write_contract import ContractGateway, contract_coordinator
from tests.test_heating_controls import flow

PATH = "/dhwCircuits/dhw1/chargeDuration"


def duration(minimum: float, maximum: float, value: float = 60) -> Resource:
    return Resource(
        PATH,
        value=value,
        has_value=True,
        metadata=ResourceMetadata(
            resource_type="floatValue",
            unit="mins",
            minimum=minimum,
            maximum=maximum,
            writable=True,
        ),
    )


def _token(item: str) -> str:
    """S-21: the HMI800 HP Light (type 240) carries the token 9."""
    return "9" if item == "240" else "1"


def system_info(*ids: str) -> Resource:
    return parse_resource(
        {
            "id": "/system/info",
            "type": "systeminfo",
            "values": [{"Id": item, "Tok": _token(item)} for item in ids],
        }
    )


async def _refused(coordinator, value: float) -> str | None:
    with pytest.raises(ServiceValidationError) as err:
        await async_set_control(coordinator, PATH, value, CHARGE_DURATION_POLICY)
    return err.value.translation_key


async def test_the_k40_writes_full_hours_once_and_refuses_others(hass) -> None:
    gateway = ContractGateway(duration(60, 2880))
    coordinator = contract_coordinator(hass, gateway)
    assessment = assess_control(gateway.state[PATH], coordinator.control_context())
    assert (assessment.ui_step, assessment.minimum) == (60, 60)
    await async_set_control(coordinator, PATH, 120, CHARGE_DURATION_POLICY)
    assert gateway.write_count("PUT", PATH) == 1
    assert gateway.state[PATH].value == 120
    assert coordinator.data[PATH].resource.value == 120
    for value in (75, 90, 150):
        assert await _refused(coordinator, value) == "extra_hot_water_full_hours"
    assert gateway.write_count() == 1


async def test_a_hmi800_hp_light_writes_full_hours(hass) -> None:
    """F-20: the component list names the HMI800 HP Light (type 240)."""
    gateway = ContractGateway(duration(15, 2880), system_info("189", "240"))
    coordinator = contract_coordinator(hass, gateway, device_type="icom")
    context = coordinator.control_context()
    assert context.hmi800_hp_light
    assessment = assess_control(gateway.state[PATH], context)
    assert (assessment.ui_step, assessment.minimum, assessment.maximum) == (
        60,
        60,
        2880,
    )
    assert await _refused(coordinator, 90) == "extra_hot_water_full_hours"
    assert gateway.write_count() == 0
    await async_set_control(coordinator, PATH, 180, CHARGE_DURATION_POLICY)
    assert gateway.write_count("PUT", PATH) == 1
    assert gateway.state[PATH].value == 180


@pytest.mark.parametrize("info", [None, ("189",)])
async def test_other_systems_keep_quarter_hours(hass, info) -> None:
    """Without a HMI800 HP Light (another controller, no component list) a
    duration from 15 minutes keeps 15-minute steps; 75 is sent."""
    resources = [duration(15, 2880)]
    if info is not None:
        resources.append(system_info(*info))
    gateway = ContractGateway(*resources)
    coordinator = contract_coordinator(hass, gateway, device_type="icom")
    assessment = assess_control(gateway.state[PATH], coordinator.control_context())
    assert (assessment.ui_step, assessment.minimum) == (15, 15)
    await async_set_control(coordinator, PATH, 75, CHARGE_DURATION_POLICY)
    assert gateway.write_count("PUT", PATH) == 1
    assert gateway.state[PATH].value == 75


async def test_a_component_list_that_is_not_current_leaves_the_limits(hass) -> None:
    """The write reads the controller from the current readings; without a
    current component list only the limits decide (15 minutes here)."""
    gateway = ContractGateway(duration(15, 2880), system_info("240"))
    coordinator = contract_coordinator(hass, gateway, device_type="icom")
    del coordinator.data["/system/info"]
    await async_set_control(coordinator, PATH, 75, CHARGE_DURATION_POLICY)
    assert gateway.write_count("PUT", PATH) == 1


async def test_a_reading_off_the_hours_stays_shown(hass) -> None:
    """Only the writes are in full hours: a reading of 90 minutes is shown."""
    gateway = ContractGateway(duration(60, 2880, value=90))
    coordinator = contract_coordinator(hass, gateway)
    assessment = assess_control(gateway.state[PATH], coordinator.control_context())
    assert assessment.eligible and assessment.current_value_issue is None
    await async_set_control(coordinator, PATH, 120, CHARGE_DURATION_POLICY)
    assert gateway.write_count("PUT", PATH) == 1


def test_the_dialog_names_the_full_hours() -> None:
    assert (
        _refusal_error(ContractRejected("extra_hot_water_full_hours"))
        == "extra_hot_water_full_hours"
    )


async def test_the_dialog_offers_full_hours_and_refuses_others(hass) -> None:
    options, coordinator, _, _ = await flow(hass)
    resource = duration(60, 2880)
    coordinator.resources[PATH] = resource
    coordinator.data[PATH] = ResourceSnapshot(resource, True, datetime.now(UTC))
    current = {PATH: resource}
    rows = await options._control_rows(current, current=current)
    (row,) = [row for row in rows if row["key"] == PATH]
    assert (row["minimum"], row["maximum"], row["step"]) == (60, 2880, 60)
    coordinator._write_service.async_write_number.reset_mock()
    options._control_displayed = None
    await options.async_step_operate()
    result = await options.async_step_operate(
        {"controls": {"changes": {PATH: 75}, "active": row["group"]}}
    )
    assert result["errors"] == {"base": "extra_hot_water_full_hours"}
    coordinator._write_service.async_write_number.assert_not_awaited()
