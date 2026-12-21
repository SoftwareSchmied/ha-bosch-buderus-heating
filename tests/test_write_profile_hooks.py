"""The context fields and the lock hooks of the controls (prepared before
the packages that fill them).

Without a new rule nothing changes: the hooks lock nothing, and a gateway
that is no iCom gateway keeps exactly its former write context. Every value
is synthetic.
"""

from __future__ import annotations

from dataclasses import replace

import pytest

from custom_components.bosch_buderus_heating import switch_program_edit, writes
from custom_components.bosch_buderus_heating.pointt import Resource, ResourceMetadata
from custom_components.bosch_buderus_heating.switch_program_edit import (
    edit_issue,
    editable_program,
    profile_issue,
)
from custom_components.bosch_buderus_heating.write_policies import (
    GENERIC_CONTEXT,
    RRC_CONTEXT,
    RRC_HEAT_PUMP_CONTEXT,
    UNCHECKED_CONTEXT,
    ControlContext,
)
from custom_components.bosch_buderus_heating.writes import (
    ControlAssessment,
    assess_control,
    profile_lock,
)
from tests.helpers.write_contract import ContractGateway, contract_coordinator
from tests.switch_program_helpers import DHW, PAYLOADS, PROGRAM_A, PROGRAM_B, resource

SYSTEM_INFO = "/system/info"
SETPOINT = "/heatingCircuits/hc1/manualRoomSetpoint"
DHW_MODE = "/dhwCircuits/dhw1/operationMode"
TOKEN = "hmi800_hp_light_profile"


def _token(item: str) -> str:
    """S-21: the HMI800 HP Light (type 240) carries the token 9."""
    return "9" if item == "240" else "1"


def system_info(*ids: str) -> Resource:
    return Resource(
        SYSTEM_INFO,
        values=tuple({"Id": item, "Tok": _token(item)} for item in ids),
        has_values=True,
        metadata=ResourceMetadata(resource_type="systeminfo"),
    )


def setpoint(value: float = 20.0) -> Resource:
    return Resource(
        SETPOINT,
        value=value,
        has_value=True,
        metadata=ResourceMetadata(
            resource_type="floatValue", unit="C", minimum=5, maximum=30, writable=True
        ),
    )


def dhw_mode() -> Resource:
    return Resource(
        DHW_MODE,
        value="Off",
        has_value=True,
        metadata=ResourceMetadata(
            resource_type="stringValue",
            writable=True,
            allowed_values=("Off", "On", "Eco"),
        ),
    )


def coordinator(hass, *resources: Resource, device_type: str | None = None):
    return contract_coordinator(
        hass, ContractGateway(setpoint(), *resources), device_type=device_type
    )


# --- the context -------------------------------------------------------------


def test_the_new_fields_are_neutral_by_default():
    context = ControlContext()
    assert (context.icom, context.hmi800_hp_light) == (False, False)
    assert (context.family, context.bus) == (None, None)
    assert context == GENERIC_CONTEXT
    for preset in (GENERIC_CONTEXT, UNCHECKED_CONTEXT, RRC_CONTEXT):
        assert not preset.icom and not preset.hmi800_hp_light
        assert preset.family is None and preset.bus is None
    assert ControlContext(rrc_plant=True, heat_pump=True) == RRC_HEAT_PUMP_CONTEXT


async def test_another_gateway_keeps_its_former_context(hass):
    # Even a component list naming the controller changes nothing there.
    plain = coordinator(hass, system_info("240"))
    assert plain.control_context() is GENERIC_CONTEXT


async def test_an_icom_gateway_is_marked_without_the_controller(hass):
    icom = coordinator(hass, system_info("189", "11"), device_type="icom")
    # P17.0: the family comes with it, read from the device type.
    assert icom.control_context() == ControlContext(icom=True, family="icom")


async def test_an_icom_gateway_without_a_component_list(hass):
    icom = coordinator(hass, device_type=" ICom ")
    assert icom.control_context() == ControlContext(icom=True, family="icom")


async def test_the_hmi800_hp_light_is_read_from_the_component_list(hass):
    icom = coordinator(hass, system_info("189", "240"), device_type="icom")
    context = icom.control_context()
    assert context == ControlContext(icom=True, hmi800_hp_light=True, family="icom")
    assert context.bus is None


async def test_the_open_room_controller_check_stays_with_an_icom_gateway(hass):
    icom = coordinator(hass, system_info("240"), device_type="icom")
    icom.room_controller_checked = False
    assert icom.control_context() == ControlContext(
        room_controller_checked=False, icom=True, hmi800_hp_light=True, family="icom"
    )


async def test_a_component_list_read_again_in_place_counts(hass):
    icom = coordinator(hass, system_info("189"), device_type="icom")
    assert not icom.control_context().hmi800_hp_light
    # Same mapping, same number of paths: only the reading changed.
    del icom.data[SYSTEM_INFO]
    icom.resources[SYSTEM_INFO] = system_info("189", "240")
    assert icom.control_context().hmi800_hp_light
    icom.resources[SYSTEM_INFO] = system_info("189")
    assert not icom.control_context().hmi800_hp_light


async def test_the_polled_component_list_comes_before_the_found_one(hass):
    icom = coordinator(hass, system_info("189"), device_type="icom")
    snapshot = icom.data[SYSTEM_INFO]
    icom.data = {
        **icom.data,
        SYSTEM_INFO: replace(snapshot, resource=system_info("240")),
    }
    assert icom.control_context().hmi800_hp_light


async def test_the_context_is_kept_while_nothing_changes(hass):
    icom = coordinator(hass, system_info("240"), device_type="icom")
    assert icom.control_context() is icom.control_context()


# --- the lock in assess_control -----------------------------------------------


@pytest.mark.parametrize(
    "context",
    [
        None,
        GENERIC_CONTEXT,
        ControlContext(icom=True),
        ControlContext(icom=True, hmi800_hp_light=True),
        ControlContext(family="icom", bus="EMS2_0"),
    ],
)
@pytest.mark.parametrize("make", [setpoint, dhw_mode])
def test_other_controls_are_not_locked(context, make):
    item = make()
    assert profile_lock(item, context) is None
    assessment = assess_control(item, context)
    assert assessment.eligible
    assert assessment == assess_control(item, GENERIC_CONTEXT)


def _level(path: str, value: float = 20.0) -> Resource:
    return Resource(
        path,
        value=value,
        has_value=True,
        metadata=ResourceMetadata(
            resource_type="floatValue", unit="C", minimum=5, maximum=60, writable=True
        ),
    )


def _program_selection(path: str) -> Resource:
    return Resource(
        path,
        value="A",
        has_value=True,
        metadata=ResourceMetadata(
            resource_type="stringValue", writable=True, allowed_values=("A", "B")
        ),
    )


HMI800_CONTEXT = ControlContext(icom=True, hmi800_hp_light=True)


@pytest.mark.parametrize(
    "item,locked",
    [
        (_program_selection("/heatingCircuits/hc1/activeSwitchProgram"), True),
        (_program_selection("/heatingCircuits/hc2/activeSwitchProgram"), True),
        (_level("/heatingCircuits/hc1/temperatureLevels/comfort2"), True),
        (_level("/heatingCircuits/hc1/temperatureLevels/eco"), True),
        # Hot water keeps its levels and programs (U-19 q1).
        (_program_selection("/dhwCircuits/dhw1/activeSwitchProgram"), False),
        (_level("/dhwCircuits/dhw1/temperatureLevels/high", 55.0), False),
        (_level("/dhwCircuits/dhw1/temperatureLevels/low", 45.0), False),
        # Another level of the heating circuit is no level control here.
        (_level("/heatingCircuits/hc1/temperatureLevels/comfort1"), False),
        (_level("/heatingCircuits/hc1/manualRoomSetpoint"), False),
    ],
)
@pytest.mark.parametrize(
    "context", [HMI800_CONTEXT, ControlContext(icom=True), GENERIC_CONTEXT, None]
)
def test_the_hmi800_locks_program_selection_and_levels_of_the_heating_circuit(
    item, locked, context
):
    """P08.9: refused before any policy, with the token as the reason; the
    same control without the controller is assessed as before."""
    hmi800 = context is not None and context.hmi800_hp_light
    expected = TOKEN if locked and hmi800 else None
    assert profile_lock(item, context) == expected
    assessment = assess_control(item, context)
    if expected is not None:
        assert assessment == ControlAssessment(None, TOKEN)
    else:
        assert assessment.rejection_reason != TOKEN
        assert assessment == assess_control(
            item, replace(HMI800_CONTEXT, hmi800_hp_light=False)
        )


@pytest.mark.parametrize("make", [setpoint, dhw_mode])
def test_a_profile_lock_refuses_before_any_policy(monkeypatch, make):
    seen = []
    context = ControlContext(icom=True, hmi800_hp_light=True)

    def lock(item, given):
        seen.append((item, given))
        return TOKEN if given.hmi800_hp_light else None

    def no_policy(*_args, **_kwargs):
        raise AssertionError("a locked control chooses no policy")

    monkeypatch.setattr(writes, "profile_lock", lock)
    monkeypatch.setattr(writes.rrc_contracts, "policy_for", no_policy)
    monkeypatch.setattr(writes, "_policy_for_path", no_policy)
    item = make()

    assert assess_control(item, context) == ControlAssessment(None, TOKEN)
    assert seen == [(item, context)]


def test_a_profile_lock_follows_the_context(monkeypatch):
    monkeypatch.setattr(
        writes,
        "profile_lock",
        lambda _item, given: TOKEN if given and given.hmi800_hp_light else None,
    )
    assert assess_control(setpoint(), ControlContext(icom=True)).eligible
    assert not writes.number_policy_for_resource(
        setpoint(), ControlContext(icom=True, hmi800_hp_light=True)
    )


async def test_the_coordinator_context_reaches_the_lock(hass, monkeypatch):
    monkeypatch.setattr(
        writes,
        "profile_lock",
        lambda _item, given: TOKEN if given and given.hmi800_hp_light else None,
    )
    icom = coordinator(hass, system_info("240"), device_type="icom")
    assessment = assess_control(setpoint(), icom.control_context())
    assert assessment.rejection_reason == TOKEN


# --- the lock in edit_issue ---------------------------------------------------


def _programs() -> dict[str, Resource]:
    return {path: resource(item) for path, item in PAYLOADS.items()}


@pytest.mark.parametrize(
    "path,locked", [(PROGRAM_A, True), (PROGRAM_B, True), (DHW, False)]
)
@pytest.mark.parametrize("ids", [("189", "240"), ("189",), ()])
def test_the_hmi800_keeps_the_heating_circuit_programs(path, locked, ids):
    """P08.9 (U-19 q1): the week programs of a heating circuit are kept with
    an HMI800 HP Light; hot water programs stay editable."""
    resources = _programs()
    if ids:
        resources[SYSTEM_INFO] = system_info(*ids)
    hmi800 = "240" in ids
    expected = TOKEN if locked and hmi800 else None
    assert profile_issue(resources[path], resources) == expected
    if expected is not None:
        assert edit_issue(resources[path], resources) == TOKEN
        assert editable_program(resources[path], resources) is None
    else:
        assert edit_issue(resources[path], resources) != TOKEN


@pytest.mark.parametrize("path", [PROGRAM_A, PROGRAM_B, DHW])
def test_a_profile_lock_comes_before_every_other_program_rule(monkeypatch, path):
    resources = _programs()
    seen = []

    def lock(item, given):
        seen.append((item.path, given))
        return TOKEN

    monkeypatch.setattr(switch_program_edit, "profile_issue", lock)
    program = resources[path]
    # Not even writable: the profile is named, not the missing flag.
    read_only = replace(program, metadata=replace(program.metadata, writable=False))

    assert edit_issue(program, resources) == TOKEN
    assert edit_issue(read_only, resources) == TOKEN
    assert editable_program(program, resources) is None
    assert seen[0] == (path, resources)


def test_the_profile_lock_needs_a_program_path(monkeypatch):
    monkeypatch.setattr(switch_program_edit, "profile_issue", lambda *_args: TOKEN)
    assert edit_issue(None, {}) == "not_switch_program"
    assert edit_issue(setpoint(), {}) == "not_switch_program"


def test_without_a_lock_the_program_rules_decide_as_before(monkeypatch):
    resources = _programs()
    before = {path: edit_issue(resources[path], resources) for path in PAYLOADS}
    monkeypatch.setattr(switch_program_edit, "profile_issue", lambda *_args: None)
    assert {path: edit_issue(resources[path], resources) for path in PAYLOADS} == (
        before
    )
