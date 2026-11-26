"""P22.2: the summer bypass of a ventilation unit as a switch and a number.

``summerBypass/enable`` is the manual release of the bypass ("yes"/"no"),
not the position of its flap; ``summerBypass/duration`` how long a release
lasts (hours, 1 to 12 on the known units). Each is a control only where the
gateway reports it writable (the switch with exactly "yes" and "no", the
number with both limits), disabled by default; the readings stay sensors.
A ventilation unit on an iCom gateway or a ModBus bus stays read only
(P17.6). A change is read fresh, sent once and read back. Every value is
synthetic.
"""

from __future__ import annotations

import pytest
from homeassistant.components.number import NumberDeviceClass
from homeassistant.const import EntityCategory

from custom_components.bosch_buderus_heating.number import build_number_descriptions
from custom_components.bosch_buderus_heating.pointt import (
    Resource,
    ResourceMetadata,
    WriteNotConfirmed,
    WriteValidationError,
)
from custom_components.bosch_buderus_heating.resource_catalog import (
    CapabilityMaturity,
    capability_maturity,
    entity_enabled_by_default,
    resource_name,
)
from custom_components.bosch_buderus_heating.select import build_select_descriptions
from custom_components.bosch_buderus_heating.sensor import build_sensor_descriptions
from custom_components.bosch_buderus_heating.switch import build_switch_descriptions
from custom_components.bosch_buderus_heating.ventilation_controls import (
    SUMMER_BYPASS_DURATION_POLICY,
    SUMMER_BYPASS_ENABLE_POLICY,
    VENTILATION_READ_ONLY,
)
from custom_components.bosch_buderus_heating.write_policies import ControlContext
from custom_components.bosch_buderus_heating.writes import WriteRefused, assess_control
from tests.helpers.write_contract import (
    CONFIRMED,
    DEVIATING,
    TIMEOUT,
    ContractGateway,
    contract_coordinator,
)

ENABLE = "/ventilation/zone1/summerBypass/enable"
DURATION = "/ventilation/zone1/summerBypass/duration"
LOCKED = (ControlContext(family="icom", icom=True), ControlContext(bus="MODBUS"))


def enable(
    value: str = "no",
    options: tuple[str, ...] = ("no", "yes"),
    *,
    writable: bool = True,
    kind: str = "stringValue",
) -> Resource:
    return Resource(
        ENABLE,
        value=value,
        has_value=True,
        metadata=ResourceMetadata(
            resource_type=kind, writable=writable, allowed_values=options
        ),
    )


def duration(
    value: float = 4.0,
    *,
    minimum: float | None = 1.0,
    maximum: float | None = 12.0,
    unit: str | None = "hours",
    writable: bool = True,
) -> Resource:
    return Resource(
        DURATION,
        value=value,
        has_value=True,
        metadata=ResourceMetadata(
            resource_type="floatValue",
            writable=writable,
            minimum=minimum,
            maximum=maximum,
            unit=unit,
        ),
    )


def switches(resource: Resource, context: ControlContext | None = None) -> list:
    return [
        item
        for item in build_switch_descriptions({resource.path: resource}, context)
        if item.resource_path == ENABLE
    ]


def numbers(resource: Resource, context: ControlContext | None = None) -> list:
    return [
        item
        for item in build_number_descriptions({resource.path: resource}, context)
        if item.resource_path == DURATION
    ]


# --------------------------------------------------------------- the switch


def test_the_release_is_a_disabled_switch_over_yes_and_no() -> None:
    (switch,) = switches(enable())
    assert switch.write_policy is SUMMER_BYPASS_ENABLE_POLICY
    assert (switch.on_value, switch.off_value) == ("yes", "no")
    assert switch.translation_key == "ventilation_summer_bypass"
    assert switch.entity_registry_enabled_default is False
    assert switch.entity_category is EntityCategory.CONFIG
    assert switch.key == "ventilation:zone1:summerBypass:enable"
    assert resource_name(ENABLE) == "Sommer-Bypass-Freigabe"
    assert resource_name(ENABLE, language="en") == "Summer bypass release"
    # No selection next to it.
    assert not [
        item
        for item in build_select_descriptions({ENABLE: enable()})
        if item.resource_path == ENABLE
    ]


@pytest.mark.parametrize(
    "resource",
    [
        enable(writable=False),
        enable(options=("no", "yes", "auto")),
        enable(options=("yes",), value="yes"),
        enable(options=("on", "off"), value="off"),
        enable(options=()),
        enable(kind="floatValue"),
    ],
    ids=["read_only", "extra", "missing", "on_off", "no_list", "other_type"],
)
def test_no_switch_without_exactly_yes_and_no(resource: Resource) -> None:
    assert switches(resource) == []
    assert not assess_control(resource).eligible


# --------------------------------------------------------------- the number


def test_the_duration_is_a_disabled_number_in_whole_hours() -> None:
    (number,) = numbers(duration())
    assert number.write_policy is SUMMER_BYPASS_DURATION_POLICY
    assert number.translation_key == "ventilation_summer_bypass_duration"
    assert number.entity_registry_enabled_default is False
    assert (number.native_min_value, number.native_max_value) == (1.0, 12.0)
    assert number.native_step == 1.0
    assert number.native_unit_of_measurement == "h"
    assert number.device_class is NumberDeviceClass.DURATION
    assert number.key == "ventilation:zone1:summerBypass:duration"
    assert resource_name(DURATION, language="en") == "Summer bypass duration"


@pytest.mark.parametrize(
    "resource",
    [
        duration(writable=False),
        duration(minimum=None),
        duration(maximum=None),
        duration(unit="%"),
    ],
    ids=["read_only", "no_minimum", "no_maximum", "not_a_duration"],
)
def test_no_number_without_a_writable_bounded_duration(resource: Resource) -> None:
    assert numbers(resource) == []


# ---------------------------------------------------- readings and locks


def test_the_readings_stay_disabled_sensors() -> None:
    resources = {ENABLE: enable(), DURATION: duration()}
    sensors = {
        item.resource_path: item
        for item in build_sensor_descriptions(resources)
        if item.resource_path in resources
    }
    assert set(sensors) == {ENABLE, DURATION}
    assert not any(item.entity_registry_enabled_default for item in sensors.values())
    assert not entity_enabled_by_default(ENABLE)
    assert not entity_enabled_by_default(DURATION)
    # Known readings with their own names, not the generic sensors of an
    # unknown resource.
    for path, item in sensors.items():
        assert capability_maturity(path) is CapabilityMaturity.UNDERSTOOD
        assert not item.value_kind.startswith("unknown_")


@pytest.mark.parametrize("context", LOCKED, ids=["icom", "modbus"])
def test_an_icom_or_modbus_ventilation_stays_read_only(
    context: ControlContext,
) -> None:
    for resource in (enable(), duration()):
        assessment = assess_control(resource, context)
        assert not assessment.eligible
        assert assessment.rejection_reason == VENTILATION_READ_ONLY
    assert switches(enable(), context) == []
    assert numbers(duration(), context) == []


# ------------------------------------------------------------ real writes


async def test_a_release_is_sent_once_and_read_back(hass) -> None:
    gateway = ContractGateway(enable())
    coordinator = contract_coordinator(hass, gateway, device_type="K40")
    gateway.read_back(CONFIRMED)
    confirmed = await coordinator.async_write_control(
        ENABLE, "yes", SUMMER_BYPASS_ENABLE_POLICY
    )
    assert confirmed.value == "yes"
    assert gateway.write_count("PUT", ENABLE) == 1
    assert gateway.write_count() == 1
    assert gateway.sent[0].value == "yes"


async def test_a_duration_is_sent_once_and_read_back(hass) -> None:
    gateway = ContractGateway(duration())
    coordinator = contract_coordinator(hass, gateway, device_type="K40")
    gateway.read_back(CONFIRMED)
    confirmed = await coordinator.async_write_control(
        DURATION, 6.0, SUMMER_BYPASS_DURATION_POLICY
    )
    assert confirmed.value == 6.0
    assert gateway.write_count("PUT", DURATION) == 1
    assert gateway.write_count() == 1


@pytest.mark.parametrize("value", [0.0, 13.0, 4.5], ids=["below", "above", "grid"])
async def test_a_duration_off_its_limits_or_grid_is_not_sent(hass, value) -> None:
    gateway = ContractGateway(duration())
    coordinator = contract_coordinator(hass, gateway, device_type="K40")
    with pytest.raises(WriteValidationError):
        await coordinator.async_write_control(
            DURATION, value, SUMMER_BYPASS_DURATION_POLICY
        )
    assert gateway.write_count() == 0


async def test_a_refusal_sends_nothing_again(hass) -> None:
    gateway = ContractGateway(enable())
    coordinator = contract_coordinator(hass, gateway, device_type="K40")
    gateway.fail_next_write(403)
    with pytest.raises(WriteRefused):
        await coordinator.async_write_control(
            ENABLE, "yes", SUMMER_BYPASS_ENABLE_POLICY
        )
    assert gateway.write_count() == 1
    assert gateway.read_back_count() == 0


async def test_a_release_that_does_not_show_is_not_confirmed(hass) -> None:
    gateway = ContractGateway(enable())
    coordinator = contract_coordinator(hass, gateway, device_type="K40")
    gateway.fail_next_write(TIMEOUT)
    gateway.read_back(DEVIATING)
    with pytest.raises(WriteNotConfirmed):
        await coordinator.async_write_control(
            ENABLE, "yes", SUMMER_BYPASS_ENABLE_POLICY
        )
    assert gateway.write_count() == 1


async def test_an_icom_gateway_cannot_write_it(hass) -> None:
    for resource, value, policy in (
        (enable(), "yes", SUMMER_BYPASS_ENABLE_POLICY),
        (duration(), 6.0, SUMMER_BYPASS_DURATION_POLICY),
    ):
        gateway = ContractGateway(resource)
        coordinator = contract_coordinator(hass, gateway, device_type="icom")
        with pytest.raises(WriteValidationError):
            await coordinator.async_write_control(resource.path, value, policy)
        assert gateway.write_count() == 0
