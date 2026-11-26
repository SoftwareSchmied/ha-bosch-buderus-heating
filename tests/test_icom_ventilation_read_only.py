"""P17.6: the ventilation of an iCom gateway or a ModBus bus is read only.

Like the app, such a unit shows its readings but offers no mode selection, no
filter run time and no schedule editing; a K30/K40 keeps its controls. The
lock applies before any request, on the cloud way and on the local way of an
iCom gateway alike. Every value is synthetic.
"""

from __future__ import annotations

import copy
from unittest.mock import AsyncMock

import pytest

from custom_components.bosch_buderus_heating.number import build_number_descriptions
from custom_components.bosch_buderus_heating.pointt import (
    Gateway,
    Resource,
    ResourceMetadata,
    WriteValidationError,
)
from custom_components.bosch_buderus_heating.select import build_select_descriptions
from custom_components.bosch_buderus_heating.switch_program_edit import (
    ProgramReadings,
    edit_issue,
    profile_issue,
)
from custom_components.bosch_buderus_heating.switch_program_service import (
    SwitchProgramService,
)
from custom_components.bosch_buderus_heating.switch_programs import (
    assess_switch_program,
)
from custom_components.bosch_buderus_heating.ventilation_controls import (
    VENTILATION_READ_ONLY,
    read_only_ventilation,
    ventilation_lock,
)
from custom_components.bosch_buderus_heating.write_policies import (
    GENERIC_CONTEXT,
    ControlContext,
)
from custom_components.bosch_buderus_heating.writes import (
    FILTER_RUN_TIME_POLICY,
    VENTILATION_OPERATION_MODE_POLICY,
    assess_control,
)
from tests import test_dynamic_controls
from tests.helpers.write_contract import ContractGateway, contract_coordinator
from tests.program_kind_helpers import CountingGateway, payloads, resource

MODE = "/ventilation/zone1/operationMode"
FILTER = "/ventilation/zone1/filter/maxRunTime"
FAN = "/ventilation/zone1/exhaustFanLevel"
VENT = "/ventilation/zone1/switchPrograms/cp"
ICOM = ControlContext(icom=True, family="icom", bus="EMS2_0")
MODBUS = ControlContext(bus="MODBUS")
K40 = ControlContext(bus="EMS2_0")


def mode(value: str = "nom") -> Resource:
    return Resource(
        MODE,
        value=value,
        has_value=True,
        metadata=ResourceMetadata(
            resource_type="stringValue",
            writable=True,
            allowed_values=("off", "min", "red", "nom", "max"),
        ),
    )


def filter_time() -> Resource:
    return Resource(
        FILTER,
        value=6.0,
        has_value=True,
        metadata=ResourceMetadata(
            resource_type="floatValue",
            writable=True,
            minimum=1.0,
            maximum=12.0,
            unit="month",
        ),
    )


def fan() -> Resource:
    return Resource(
        FAN,
        value="nom",
        has_value=True,
        metadata=ResourceMetadata(resource_type="stringValue"),
    )


def resources() -> dict[str, Resource]:
    return {item.path: item for item in (mode(), filter_time(), fan())}


def test_the_rule():
    assert read_only_ventilation("icom", None)
    assert read_only_ventilation("icom", "EMS2_0")
    assert read_only_ventilation(None, "MODBUS")
    assert not read_only_ventilation(None, "EMS2_0")
    assert not read_only_ventilation("wddw2", None)
    assert not read_only_ventilation(None, None)
    assert ventilation_lock(MODE, "icom", None) == VENTILATION_READ_ONLY
    assert ventilation_lock(FILTER, None, "MODBUS") == VENTILATION_READ_ONLY
    # The readings stay.
    assert ventilation_lock(FAN, "icom", None) is None
    assert ventilation_lock(MODE, None, "EMS2_0") is None


@pytest.mark.parametrize("context", [ICOM, MODBUS])
def test_no_ventilation_control_on_an_icom_gateway_or_modbus(context):
    for item in (mode(), filter_time()):
        assessment = assess_control(item, context)
        assert assessment.policy is None
        assert assessment.rejection_reason == VENTILATION_READ_ONLY
    assert not [
        item
        for item in build_select_descriptions(resources(), context)
        if item.resource_path == MODE
    ]
    assert not [
        item
        for item in build_number_descriptions(resources(), context)
        if item.resource_path == FILTER
    ]


@pytest.mark.parametrize("context", [None, GENERIC_CONTEXT, K40])
def test_a_k40_keeps_its_ventilation_controls(context):
    assert assess_control(mode(), context).policy is VENTILATION_OPERATION_MODE_POLICY
    assert assess_control(filter_time(), context).policy is FILTER_RUN_TIME_POLICY
    (select,) = [
        item
        for item in build_select_descriptions(resources(), context)
        if item.resource_path == MODE
    ]
    # Still enabled by default there (a confirmed function).
    assert select.entity_registry_enabled_default is True
    assert [
        item.resource_path
        for item in build_number_descriptions(resources(), context)
        if item.resource_path == FILTER
    ] == [FILTER]


@pytest.mark.parametrize(
    ("device_type", "bus"), [("icom", "EMS2_0"), ("icom", None), ("K40", "MODBUS")]
)
async def test_a_write_is_refused_without_any_request(hass, device_type, bus):
    state = [mode(), filter_time()]
    if bus is not None:
        state.append(
            Resource(
                "/system/bus",
                value=bus,
                has_value=True,
                metadata=ResourceMetadata(resource_type="stringValue"),
            )
        )
    gateway = ContractGateway(*state)
    coordinator = contract_coordinator(hass, gateway, device_type=device_type)
    with pytest.raises(WriteValidationError):
        await coordinator.async_write_control(
            MODE, "max", VENTILATION_OPERATION_MODE_POLICY
        )
    with pytest.raises(WriteValidationError):
        await coordinator.async_write_control(FILTER, 8.0, FILTER_RUN_TIME_POLICY)
    assert gateway.sent == []
    assert gateway.reads == []


async def test_the_local_way_keeps_the_same_lock(hass):
    # P16: a local write runs through the same context and refuses first.
    gateway = ContractGateway(mode(), filter_time())
    coordinator = contract_coordinator(hass, gateway, device_type="icom")
    local = AsyncMock()
    coordinator.local_write_client = lambda: local
    with pytest.raises(WriteValidationError):
        await coordinator.async_write_control(
            MODE, "max", VENTILATION_OPERATION_MODE_POLICY
        )
    assert local.method_calls == []
    assert gateway.sent == [] and gateway.reads == []


async def test_a_k40_still_writes_its_mode(hass):
    gateway = ContractGateway(mode())
    coordinator = contract_coordinator(hass, gateway, device_type="K40")
    await coordinator.async_write_control(
        MODE, "max", VENTILATION_OPERATION_MODE_POLICY
    )
    assert gateway.write_count("PUT", MODE) == 1


# --- the program --------------------------------------------------------------


def program_readings() -> dict[str, Resource]:
    data = payloads("connectkey/ventilation-switch-program.json")
    return {path: resource(item) for path, item in data.items()}


@pytest.mark.parametrize("context", [ICOM, MODBUS])
def test_the_program_is_read_only_there(context):
    data = program_readings()
    assert edit_issue(data[VENT], data) is None
    readings = ProgramReadings(data, context)
    assert profile_issue(data[VENT], readings) == VENTILATION_READ_ONLY
    assert edit_issue(data[VENT], readings) == VENTILATION_READ_ONLY
    # It stays readable.
    assert assess_switch_program(data[VENT]).supported


@pytest.mark.parametrize("context", [None, GENERIC_CONTEXT, K40])
def test_the_program_stays_editable_elsewhere(context):
    data = program_readings()
    assert edit_issue(data[VENT], ProgramReadings(data, context)) is None


@pytest.fixture
def environment(hass, enable_custom_integrations):
    yield from test_dynamic_controls.environment.__wrapped__(hass)


async def test_an_icom_program_write_sends_nothing(environment):
    coordinator, client, _ = environment
    coordinator.gateway = Gateway("synthetic-gateway", device_type="icom")
    coordinator._switch_program_service = SwitchProgramService(
        client, sleep=AsyncMock()
    )
    gateway = CountingGateway(
        coordinator, client, payloads("connectkey/ventilation-switch-program.json")
    )
    readings = coordinator.switch_program_readings()
    assert isinstance(readings, ProgramReadings)
    assert readings.control_context is not None
    assert readings.control_context.family == "icom"
    assert edit_issue(readings[VENT], readings) == VENTILATION_READ_ONLY
    reading = gateway.read(VENT)
    week = copy.deepcopy(assess_switch_program(reading).points)
    with pytest.raises(WriteValidationError):
        await coordinator.async_write_switch_program(reading, week)
    assert gateway.raw_puts == [] and gateway.object_puts == []
