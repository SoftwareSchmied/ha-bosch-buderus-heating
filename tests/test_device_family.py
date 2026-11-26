"""P17.0: the device family and the bus in the write context.

Only the reported device type names the family, never a model name; the bus
comes from /system/bus. Without a family and a bus every path keeps its
generic policy. Every value is synthetic.
"""

from __future__ import annotations

import pytest

from custom_components.bosch_buderus_heating import family_controls
from custom_components.bosch_buderus_heating.device_family import (
    bus_of,
    context_family,
    family_of,
    k21_class,
)
from custom_components.bosch_buderus_heating.family_controls import FamilyRule
from custom_components.bosch_buderus_heating.pointt import Resource, ResourceMetadata
from custom_components.bosch_buderus_heating.write_policies import (
    GENERIC_CONTEXT,
    ControlContext,
    EnumWritePolicy,
)
from custom_components.bosch_buderus_heating.writes import (
    DHW_OPERATION_MODE_POLICY,
    _policy_for_path,
    assess_control,
)
from tests.helpers.write_contract import ContractGateway, contract_coordinator

BUS = "/system/bus"
DHW_MODE = "/dhwCircuits/dhw1/operationMode"


def bus(value: object) -> Resource:
    return Resource(
        BUS,
        value=value,
        has_value=True,
        metadata=ResourceMetadata(resource_type="stringValue"),
    )


def dhw_mode(*options: str, value: str = "Off") -> Resource:
    return Resource(
        DHW_MODE,
        value=value,
        has_value=True,
        metadata=ResourceMetadata(
            resource_type="stringValue", writable=True, allowed_values=options
        ),
    )


@pytest.mark.parametrize(
    ("device_type", "family"),
    [
        ("icom", "icom"),
        (" ICom ", "icom"),
        ("wddw2", "wddw2"),
        ("WDDW2", "wddw2"),
        ("rac", "rac"),
        ("k21", "k21"),
        ("K21RF", "k21"),
        ("rrc2", "other"),
        ("K40", "other"),
        ("", "other"),
        (None, "other"),
        # A model name that only contains a family name is no family.
        ("Logamatic K21 gateway", "other"),
        ("icom gateway", "other"),
    ],
)
def test_the_family_comes_from_the_device_type_alone(device_type, family):
    assert family_of(device_type) == family
    assert context_family(device_type) == (None if family == "other" else family)


@pytest.mark.parametrize(
    ("device_type", "klass"),
    [
        ("k21", "k21"),
        ("K21", "k21"),
        (" k21rf ", "k21rf"),
        ("K21RF", "k21rf"),
        ("K21 RF", None),
        ("MX210 K21", None),
        ("k210", None),
        (None, None),
    ],
)
def test_the_k21_classes(device_type, klass):
    assert k21_class(device_type) == klass


@pytest.mark.parametrize(
    ("value", "known"),
    [
        ("EMS2_0", "EMS2_0"),
        ("EMS1_0", "EMS1_0"),
        ("ems1.0", "EMS1_0"),
        ("CAN", "CAN"),
        ("can", "CAN"),
        ("MODBUS", "MODBUS"),
        ("No_Bus", "No_Bus"),
        ("Detecting", None),
        ("", None),
        (1, None),
        (None, None),
    ],
)
def test_the_bus_in_its_usual_spelling(value, known):
    assert bus_of(value) == known


async def test_a_plain_gateway_keeps_the_plain_context(hass):
    plain = contract_coordinator(hass, ContractGateway(dhw_mode("Off", "high")))
    assert plain.control_context() is GENERIC_CONTEXT


async def test_family_and_bus_reach_the_context(hass):
    gateway = ContractGateway(dhw_mode("Off", "high"), bus("CAN"))
    icom = contract_coordinator(hass, gateway, device_type="icom")
    context = icom.control_context()
    assert (context.icom, context.family, context.bus) == (True, "icom", "CAN")
    wddw2 = contract_coordinator(hass, ContractGateway(), device_type="wddw2")
    assert wddw2.control_context() == ControlContext(family="wddw2")


async def test_a_bus_reading_alone_reaches_the_context(hass):
    gateway = ContractGateway(bus("MODBUS"))
    other = contract_coordinator(hass, gateway, device_type="K40")
    assert other.control_context() == ControlContext(bus="MODBUS")


async def test_an_unknown_bus_is_none(hass):
    gateway = ContractGateway(bus("Detecting"))
    icom = contract_coordinator(hass, gateway, device_type="icom")
    assert icom.control_context().bus is None


async def test_a_bus_read_again_in_place_counts(hass):
    gateway = ContractGateway(bus("EMS2_0"))
    icom = contract_coordinator(hass, gateway, device_type="icom")
    assert icom.control_context().bus == "EMS2_0"
    del icom.data[BUS]
    icom.resources[BUS] = bus("CAN")
    assert icom.control_context().bus == "CAN"
    first = icom.control_context()
    assert icom.control_context() is first


_LEGACY = EnumWritePolicy(
    r"^/dhwCircuits/dhw[0-9]+/operationMode$",
    frozenset({"stringValue"}),
    frozenset({"on", "off"}),
    known_only=True,
    enabled_by_default=False,
)


@pytest.fixture
def legacy_rule(monkeypatch):
    rule = FamilyRule(_LEGACY, frozenset({"icom"}), frozenset({"CAN"}))
    monkeypatch.setattr(family_controls, "RULES", (rule,))
    family_controls._policy_for.cache_clear()
    yield rule
    family_controls._policy_for.cache_clear()


@pytest.mark.parametrize(
    "context",
    [
        None,
        GENERIC_CONTEXT,
        ControlContext(icom=True, family="icom"),
        ControlContext(icom=True, family="icom", bus="EMS2_0"),
        ControlContext(family="wddw2", bus="CAN"),
        ControlContext(bus="CAN"),
    ],
)
def test_a_family_rule_applies_only_to_its_family_and_bus(legacy_rule, context):
    resource = dhw_mode("off", "on", "Off", "high")
    assert assess_control(resource, context).policy is DHW_OPERATION_MODE_POLICY


def test_a_family_rule_comes_before_the_generic_policy(legacy_rule):
    resource = dhw_mode("off", "on", "auto", value="on")
    context = ControlContext(icom=True, family="icom", bus="CAN")
    assessment = assess_control(resource, context)
    assert assessment.policy is _LEGACY
    assert assessment.eligible
    # Known codes only; the path's own policy stays a function of the path.
    assert assessment.options == ("off", "on")
    assert _policy_for_path(DHW_MODE) is DHW_OPERATION_MODE_POLICY
    assert family_controls.owns(_LEGACY)
    assert not family_controls.owns(DHW_OPERATION_MODE_POLICY)
