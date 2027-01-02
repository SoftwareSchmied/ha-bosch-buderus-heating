"""Z1: selecting the active weekly program A/B of an EMS/iCom heating circuit."""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path

import pytest
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers.translation import async_get_translations

from custom_components.bosch_buderus_heating.const import DOMAIN
from custom_components.bosch_buderus_heating.controls_flow import controls
from custom_components.bosch_buderus_heating.coordinator import Freshness
from custom_components.bosch_buderus_heating.discovery_inventory import (
    resource_from_data,
)
from custom_components.bosch_buderus_heating.pointt import WriteValidationError
from custom_components.bosch_buderus_heating.select import (
    BoschBuderusSelect,
    build_select_descriptions,
)
from custom_components.bosch_buderus_heating.switch_program_select import (
    SwitchProgramSelect,
    descriptions,
)
from custom_components.bosch_buderus_heating.switch_program_selection import (
    ACTIVE_SWITCH_PROGRAM_POLICY,
    PROGRAM_NOT_READABLE,
    offered_programs,
)
from custom_components.bosch_buderus_heating.writes import (
    ContractRejected,
    assess_control,
)
from tests import test_dynamic_controls
from tests.helpers.write_contract import write_error
from tests.switch_program_helpers import (
    ACTIVE,
    PROGRAM_A,
    PROGRAM_B,
    Gateway,
    payload,
    resource,
)
from tests.test_dynamic_controls import setup_selects

CAPTURE = (
    Path(__file__).parent / "fixtures/contracts/captures/k40-cloud-2026-11-05.json"
)


@pytest.fixture
def environment(hass, enable_custom_integrations):
    yield from test_dynamic_controls.environment.__wrapped__(hass)


async def program_select(hass, environment) -> SwitchProgramSelect | None:
    added: list[object] = []
    await setup_selects(hass, environment[2], added.extend)
    found = [item for item in added if isinstance(item, SwitchProgramSelect)]
    # Never also the generic enum select of the same path.
    assert not any(
        isinstance(item, BoschBuderusSelect)
        and item.entity_description.resource_path == ACTIVE
        for item in added
    )
    return found[0] if found else None


def readings(**changes) -> dict:
    items = {
        path: resource(payload(path))
        for path in (
            ACTIVE,
            PROGRAM_A,
            PROGRAM_B,
            "/heatingCircuits/hc1/switchPrograms/nameA",
        )
    }
    for path, item in changes.items():
        if item is None:
            items.pop(path)
        else:
            items[path] = item
    return items


def test_two_readable_programs_give_one_selection():
    (description,) = descriptions(readings())
    assert description.resource_path == ACTIVE
    assert description.key == "heatingCircuits:hc1:activeSwitchProgram"
    assert assess_control(readings()[ACTIVE]).policy is ACTIVE_SWITCH_PROGRAM_POLICY


@pytest.mark.parametrize(
    "changes",
    [
        # The own plant: only program A is allowed.
        {ACTIVE: resource(payload(ACTIVE) | {"allowedValues": ["A"]})},
        # P06.1: one value alone, whatever it is.
        {
            ACTIVE: resource(
                payload(ACTIVE)
                | {"allowedValues": ["HP_OPTIMIZED"], "value": "HP_OPTIMIZED"}
            )
        },
        # An empty or unprintable value the gateway lists (invalid_options).
        {ACTIVE: resource(payload(ACTIVE) | {"allowedValues": ["A", "B", ""]})},
        {ACTIVE: resource(payload(ACTIVE) | {"allowedValues": ["A", "B", "X\n"]})},
        # The current program is not among the allowed ones.
        {ACTIVE: resource(payload(ACTIVE) | {"value": "C"})},
        {ACTIVE: resource(payload(ACTIVE) | {"writeable": 0})},
        # Program B cannot be read, or is no program.
        {PROGRAM_B: None},
        {PROGRAM_B: resource(payload(PROGRAM_B) | {"type": "stringValue"})},
    ],
)
def test_no_selection_without_two_valid_programs(changes):
    assert descriptions(readings(**changes)) == ()


@pytest.mark.parametrize(
    "change", [{"switchPointTimeRaster": 7}, {"switchPoints": "unreadable"}]
)
def test_a_program_in_a_form_not_shown_here_can_still_be_selected(change):
    """The gateway runs the selected program on its own."""
    (description,) = descriptions(
        readings(**{PROGRAM_B: resource(payload(PROGRAM_B) | change)})
    )
    assert description.resource_path == ACTIVE


def test_the_real_heat_pump_capture_has_no_selection():
    data = json.loads(CAPTURE.read_text(encoding="utf-8"))
    resources = {
        path: resource_from_data(item) for path, item in data["resources"].items()
    }
    assert resources[ACTIVE].metadata.allowed_values == ("A",)
    assert descriptions(resources) == ()
    assert not any(
        item.resource_path == ACTIVE for item in build_select_descriptions(resources)
    )


async def test_the_select_switches_the_program_once_and_confirms(hass, environment):
    coordinator, client, _ = environment
    gateway = Gateway(coordinator, client)
    entity = await program_select(hass, environment)
    assert entity is not None and entity.available
    assert entity.options == ["a", "b"]
    assert entity.current_option == "a"
    assert entity.extra_state_attributes == {
        "program_names": {"a": "Home office"},
        "program_name": "Home office",
    }
    await entity.async_select_option("b")
    assert gateway.value_puts == [(ACTIVE, "B")]
    assert gateway.raw_puts == []
    assert entity.current_option == "b"
    assert coordinator.data[ACTIVE].freshness is Freshness.FRESH
    # The selection and the program were read again with the write.
    bulk = client.get_resources_bulk.await_args.args[1]
    assert set(bulk) == {ACTIVE, PROGRAM_B}


async def test_a_program_changed_meanwhile_sends_nothing(hass, environment):
    coordinator, client, _ = environment
    gateway = Gateway(coordinator, client)
    entity = await program_select(hass, environment)
    gateway.change(PROGRAM_B, switchPointTimeRaster=30)
    with pytest.raises(ServiceValidationError):
        await entity.async_select_option("b")
    assert gateway.value_puts == []


async def test_an_option_no_longer_offered_is_refused(hass, environment):
    coordinator, client, _ = environment
    Gateway(coordinator, client)
    entity = await program_select(hass, environment)
    coordinator.data[PROGRAM_B] = replace(
        coordinator.data[PROGRAM_B], freshness=Freshness.STALE
    )
    assert not entity.available
    with pytest.raises(ServiceValidationError):
        await entity.async_select_option("b")
    client.put_resource_value.assert_not_awaited()


async def test_the_write_path_refuses_a_program_without_a_reading(environment):
    coordinator, client, _ = environment
    gateway = Gateway(coordinator, client)
    del coordinator.data[PROGRAM_B]
    with pytest.raises(ContractRejected) as error:
        await coordinator.async_write_control(ACTIVE, "B", ACTIVE_SWITCH_PROGRAM_POLICY)
    assert error.value.reason == PROGRAM_NOT_READABLE
    assert gateway.value_puts == []


async def test_an_unconfirmed_switch_is_reported(hass, environment):
    coordinator, client, _ = environment
    gateway = Gateway(coordinator, client)
    entity = await program_select(hass, environment)

    async def ignored(gw, path, value):
        gateway.value_puts.append((path, value))

    client.put_resource_value.side_effect = ignored
    with pytest.raises(HomeAssistantError) as error:
        await entity.async_select_option("b")
    assert error.value.translation_key == "write_not_confirmed"
    assert gateway.value_puts == [(ACTIVE, "B")]


def test_the_operate_dialog_leaves_the_program_to_its_select(environment):
    coordinator, client, _ = environment
    Gateway(coordinator, client)
    assert ACTIVE not in controls(coordinator)


@pytest.mark.parametrize("language", ["de", "en"])
async def test_option_and_error_texts_exist(hass, enable_custom_integrations, language):
    entity = await async_get_translations(hass, language, "entity", {DOMAIN})
    prefix = f"component.{DOMAIN}.entity.select.active_switch_program.state."
    assert entity[prefix + "a"].endswith("A") and entity[prefix + "b"].endswith("B")
    assert (
        entity[prefix + "hp_optimized"]
        == {
            "de": "Kein Zeitprogramm",
            "en": "No time program",
        }[language]
    )
    errors = await async_get_translations(hass, language, "exceptions", {DOMAIN})
    assert errors[f"component.{DOMAIN}.exceptions.{PROGRAM_NOT_READABLE}.message"]


# P06.1: every value the gateway allows, such as HP_OPTIMIZED (no time program).
FURTHER = ["A", "B", "HP_OPTIMIZED"]


def further(value: str = "A", allowed: list[str] | None = None) -> dict:
    return payload(ACTIVE) | {"allowedValues": allowed or FURTHER, "value": value}


@pytest.mark.parametrize(
    ("allowed", "value", "options"),
    [
        (["A", "B", "C"], "A", ("A", "B", "C")),
        (["HP_OPTIMIZED", "B", "A"], "A", ("A", "B", "HP_OPTIMIZED")),
        (["A", "HP_OPTIMIZED"], "HP_OPTIMIZED", ("A", "HP_OPTIMIZED")),
        (["Z", "HP_OPTIMIZED", "A", "B"], "Z", ("A", "B", "HP_OPTIMIZED", "Z")),
    ],
)
def test_further_values_are_offered_after_the_programs(allowed, value, options):
    resources = readings(**{ACTIVE: resource(further(value, allowed))})
    assert len(descriptions(resources)) == 1
    assessment = assess_control(resources[ACTIVE])
    assert assessment.policy is ACTIVE_SWITCH_PROGRAM_POLICY
    assert offered_programs(assessment.options, ACTIVE, resources) == options


def test_a_program_that_cannot_be_read_leaves_only_itself_out():
    """S-10: an unreadable program is left out, the other values stay."""
    resources = readings(**{ACTIVE: resource(further()), PROGRAM_B: None})
    assert len(descriptions(resources)) == 1
    options = assess_control(resources[ACTIVE]).options
    assert offered_programs(options, ACTIVE, resources) == ("A", "HP_OPTIMIZED")
    # The current program stays the current value even when unreadable.
    resources = readings(**{ACTIVE: resource(further("B")), PROGRAM_B: None})
    assert offered_programs(options, ACTIVE, resources) == ("A", "B", "HP_OPTIMIZED")
    # Fewer than two values left: no selection.
    resources = readings(
        **{ACTIVE: resource(further("A", ["A", "B"])), PROGRAM_B: None}
    )
    assert descriptions(resources) == ()
    assert offered_programs(("A", "B"), ACTIVE, resources) == ()


async def test_an_unreadable_current_program_is_shown_but_not_selected(
    hass, environment
):
    """S-10: the current program B cannot be read: it is the current option,
    the others can be selected, selecting B again sends nothing."""
    coordinator, client, _ = environment
    gateway = Gateway(coordinator, client, **{ACTIVE: further("B")})
    del coordinator.data[PROGRAM_B]
    entity = await program_select(hass, environment)
    assert entity is not None and entity.available
    assert entity.options == ["a", "b", "hp_optimized"]
    assert entity.current_option == "b"
    with pytest.raises(ServiceValidationError):
        await entity.async_select_option("b")
    assert gateway.value_puts == []
    await entity.async_select_option("a")
    assert gateway.value_puts == [(ACTIVE, "A")]


async def test_a_further_value_is_an_option_and_the_current_one(hass, environment):
    coordinator, client, _ = environment
    Gateway(coordinator, client, **{ACTIVE: further("HP_OPTIMIZED")})
    entity = await program_select(hass, environment)
    assert entity is not None and entity.available
    assert entity.options == ["a", "b", "hp_optimized"]
    assert entity.current_option == "hp_optimized"
    # Names only for the programs A and B.
    assert entity.extra_state_attributes == {
        "program_names": {"a": "Home office"},
        "program_name": None,
    }


async def test_selecting_a_further_value_reads_no_program(hass, environment):
    coordinator, client, _ = environment
    gateway = Gateway(coordinator, client, **{ACTIVE: further("A")})
    entity = await program_select(hass, environment)
    assert entity.options == ["a", "b", "hp_optimized"]
    await entity.async_select_option("hp_optimized")
    assert gateway.value_puts == [(ACTIVE, "HP_OPTIMIZED")]
    assert entity.current_option == "hp_optimized"
    # Only the selection itself was read with the write, no program.
    bulk = client.get_resources_bulk.await_args.args[1]
    assert set(bulk) == {ACTIVE}


async def test_a_further_value_needs_no_readable_program(environment):
    coordinator, client, _ = environment
    gateway = Gateway(coordinator, client, **{ACTIVE: further("A")})
    del coordinator.data[PROGRAM_A]
    del coordinator.data[PROGRAM_B]
    await coordinator.async_write_control(
        ACTIVE, "HP_OPTIMIZED", ACTIVE_SWITCH_PROGRAM_POLICY
    )
    assert gateway.value_puts == [(ACTIVE, "HP_OPTIMIZED")]
    assert coordinator.data[ACTIVE].resource.value == "HP_OPTIMIZED"


async def test_program_a_without_a_reading_is_refused_next_to_a_further_value(
    environment,
):
    coordinator, client, _ = environment
    gateway = Gateway(coordinator, client, **{ACTIVE: further("HP_OPTIMIZED")})
    del coordinator.data[PROGRAM_A]
    with pytest.raises(ContractRejected) as error:
        await coordinator.async_write_control(ACTIVE, "A", ACTIVE_SWITCH_PROGRAM_POLICY)
    assert error.value.reason == PROGRAM_NOT_READABLE
    assert gateway.value_puts == []


@pytest.mark.parametrize("value", ["C", "hp_optimized", ""])
async def test_a_value_the_gateway_does_not_list_is_never_written(environment, value):
    coordinator, client, _ = environment
    gateway = Gateway(coordinator, client, **{ACTIVE: further("A")})
    with pytest.raises(WriteValidationError):
        await coordinator.async_write_control(
            ACTIVE, value, ACTIVE_SWITCH_PROGRAM_POLICY
        )
    assert gateway.value_puts == []


@pytest.mark.parametrize("status", [400, 403, 409])
async def test_a_refused_further_value_is_sent_once_and_not_read_back(
    hass, environment, status
):
    coordinator, client, _ = environment
    gateway = Gateway(coordinator, client, **{ACTIVE: further("A")})
    entity = await program_select(hass, environment)

    async def refused(gw, path, value):
        gateway.value_puts.append((path, value))
        raise write_error(status, path)

    client.put_resource_value.side_effect = refused
    reads_before = (
        client.get_resource.await_count + client.get_resources_bulk.await_count
    )
    with pytest.raises(HomeAssistantError) as error:
        await entity.async_select_option("hp_optimized")
    assert error.value.translation_key == "write_refused"
    assert gateway.value_puts == [(ACTIVE, "HP_OPTIMIZED")]
    # The fresh read before the PUT only; nothing read back.
    reads_after = (
        client.get_resource.await_count + client.get_resources_bulk.await_count
    )
    assert reads_after - reads_before == 1
    assert entity.current_option == "a"
