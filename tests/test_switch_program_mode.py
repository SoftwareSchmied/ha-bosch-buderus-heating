"""P06.6: the program type of a heating circuit, changed after a confirmation.

Only the type is written (one PUT, read back); the switch points are not
converted, the programs A and B are read once afterwards. Every write test
runs the real coordinator write and counts the PUT requests.
"""

from __future__ import annotations

import copy
from unittest.mock import AsyncMock

import pytest

from custom_components.bosch_buderus_heating.pointt import (
    AccessTokenRejected,
    RateLimited,
    UnexpectedHttpStatus,
    WriteNotConfirmed,
    WriteRefused,
    WriteValidationError,
)
from custom_components.bosch_buderus_heating.switch_program_edit import (
    mode_change_targets,
)
from custom_components.bosch_buderus_heating.switch_program_service import (
    SwitchProgramService,
)
from custom_components.bosch_buderus_heating.write_policies import ContractRejected
from tests import test_dynamic_controls
from tests.program_kind_helpers import CountingGateway
from tests.switch_program_helpers import MODE, PAYLOADS, PROGRAM_A, PROGRAM_B, resource


def mode(**change):
    return resource(copy.deepcopy(PAYLOADS[MODE]) | change)


@pytest.mark.parametrize(
    ("change", "targets"),
    [
        ({}, ("absolute",)),
        ({"value": "absolute"}, ("levels",)),
        ({"value": "level", "allowedValues": ["level"]}, ()),
        ({"allowedValues": ["levels"]}, ()),
        ({"allowedValues": ["levels", "level"]}, ()),
        ({"writeable": 0}, ()),
        ({"value": "heating", "allowedValues": ["heating", "absolute"]}, ()),
        ({"allowedValues": ["absolute"]}, ()),
        ({"available": False}, ()),
    ],
)
def test_only_a_listed_type_of_the_other_kind_is_offered(change, targets):
    assert mode_change_targets(mode(**change)) == targets
    assert mode_change_targets(None) == ()


@pytest.fixture
def environment(hass, enable_custom_integrations):
    yield from test_dynamic_controls.environment.__wrapped__(hass)


@pytest.fixture
def gateway(environment):
    coordinator, client, _ = environment
    coordinator._switch_program_service = SwitchProgramService(
        client, sleep=AsyncMock()
    )
    return CountingGateway(coordinator, client, copy.deepcopy(PAYLOADS))


async def test_the_type_is_written_once_and_the_programs_are_read_again(gateway):
    coordinator = gateway.coordinator
    shown = coordinator.data[MODE].resource
    await coordinator.async_write_switch_program_mode(shown, "absolute")
    assert gateway.value_puts == [(MODE, "absolute")]
    assert gateway.raw_puts == []
    after = gateway.gets[gateway.gets.index(MODE, 1) :]
    assert PROGRAM_A in after and PROGRAM_B in after
    assert coordinator.data[MODE].resource.value == "absolute"
    # The switch points are not converted: the programs stay as read.
    assert coordinator.data[PROGRAM_A].resource == gateway.read(PROGRAM_A)


async def test_a_type_changed_in_between_sends_nothing(gateway):
    coordinator = gateway.coordinator
    shown = coordinator.data[MODE].resource
    gateway.change(MODE, value="absolute")
    with pytest.raises(ContractRejected, match="program_mode_changed"):
        await coordinator.async_write_switch_program_mode(shown, "levels")
    with pytest.raises(ContractRejected, match="program_mode_changed"):
        await coordinator.async_write_switch_program_mode(shown, "absolute")
    assert gateway.puts == 0


async def test_a_type_not_listed_is_never_written(gateway):
    coordinator = gateway.coordinator
    shown = coordinator.data[MODE].resource
    with pytest.raises(WriteValidationError):
        await coordinator.async_write_switch_program_mode(shown, "level")
    with pytest.raises(WriteValidationError):
        await coordinator.async_write_switch_program_mode(
            coordinator.data[PROGRAM_A].resource, "absolute"
        )
    assert gateway.puts == 0


async def test_an_old_type_in_the_read_back_is_not_confirmed_and_not_sent_again(
    gateway,
):
    gateway.ignore_writes = True
    coordinator = gateway.coordinator
    with pytest.raises(WriteNotConfirmed):
        await coordinator.async_write_switch_program_mode(
            coordinator.data[MODE].resource, "absolute"
        )
    assert gateway.value_puts == [(MODE, "absolute")]


@pytest.mark.parametrize("status", [400, 403, 409, 412])
async def test_a_refusal_changes_nothing_and_reads_nothing_back(gateway, status):
    coordinator = gateway.coordinator
    shown = coordinator.data[MODE].resource
    puts: list[str] = []

    async def refused(gw, path, value, **_kwargs):
        puts.append(path)
        raise UnexpectedHttpStatus(status)

    gateway.client.put_resource_value.side_effect = refused
    reads_before = len(gateway.gets)
    with pytest.raises(WriteRefused):
        await coordinator.async_write_switch_program_mode(shown, "absolute")
    assert puts == [MODE]
    # Only the fresh reading before the PUT; nothing is read back.
    assert gateway.gets[reads_before:] == [MODE]
    assert coordinator.data[MODE].resource.value == "levels"


@pytest.mark.parametrize("refusal", ["rate_limited", "sign_in"])
async def test_a_confirmed_type_stays_confirmed_when_the_programs_meet_a_refusal(
    gateway, refusal
):
    # X64 (B-H2): the type is confirmed; reading program A then meets a rate
    # limit or a refused sign-in. The change is reported as done and the new
    # type shown; the refusal still takes effect, program B is not asked.
    coordinator = gateway.coordinator
    shown = coordinator.data[MODE].resource
    sign_ins: list[str] = []
    coordinator._request_reauthentication = lambda: sign_ins.append("asked")
    error = (
        RateLimited(retry_after=600)
        if refusal == "rate_limited"
        else AccessTokenRejected("rejected")
    )

    async def reading(gw, path, **kwargs):
        if path == PROGRAM_A and gateway.value_puts:
            gateway.gets.append(path)
            raise error
        return await gateway.get(gw, path, **kwargs)

    gateway.client.get_resource.side_effect = reading
    await coordinator.async_write_switch_program_mode(shown, "absolute")
    assert gateway.value_puts == [(MODE, "absolute")]
    assert coordinator.data[MODE].resource.value == "absolute"
    after = gateway.gets[gateway.gets.index(PROGRAM_A) :]
    assert after == [PROGRAM_A]
    if refusal == "rate_limited":
        assert coordinator._cloud_backoff_until > 0 and sign_ins == []
    else:
        assert sign_ins == ["asked"]


# The dialog ------------------------------------------------------------------


async def test_the_dialog_offers_the_change_and_needs_the_confirmation(
    hass, environment
):
    from tests.test_switch_program_flow import _options, make_flow

    hass.config.language = "en"
    flow, gateway = make_flow(hass, environment)
    first = await flow.async_step_switch_programs()
    labels = {item["value"]: item["label"] for item in _options(first, "program")}
    key = f"mode:1:{MODE}"
    assert labels[key].endswith("(change program type)")
    step = await flow.async_step_switch_programs({"program": key})
    assert step["step_id"] == "switch_program_mode"
    assert [item["value"] for item in _options(step, "target")] == ["absolute"]
    assert step["description_placeholders"]["current"] == "Temperature Levels"
    confirm = await flow.async_step_switch_program_mode({"target": "absolute"})
    assert confirm["step_id"] == "switch_program_mode_confirm"
    again = await flow.async_step_switch_program_mode_confirm({"confirm": False})
    assert again["errors"] == {"confirm": "switch_program_mode_confirm_required"}
    assert gateway.value_puts == []

    original = gateway.put_value

    async def converting(gw, path, value):
        # This gateway shows the programs as temperatures after the change.
        await original(gw, path, value)
        for program in (PROGRAM_A, PROGRAM_B):
            for point in gateway.payloads[program]["switchPoints"]:
                point["setpoint"] = "21.0"

    gateway.client.put_resource_value.side_effect = converting
    done = await flow.async_step_switch_program_mode_confirm({"confirm": True})
    assert gateway.value_puts == [(MODE, "absolute")]
    assert gateway.raw_puts == []
    # On to program A as the gateway now reports it: a temperature program.
    assert done["step_id"] == "switch_program_week"
    assert flow._sp_choice is not None and flow._sp_choice.program.numeric


async def test_after_the_change_a_program_that_does_not_fit_leads_to_the_list(
    hass, environment
):
    from tests.test_switch_program_flow import make_flow

    flow, gateway = make_flow(hass, environment)
    await flow.async_step_switch_programs({"program": f"mode:1:{MODE}"})
    await flow.async_step_switch_program_mode({"target": "absolute"})
    done = await flow.async_step_switch_program_mode_confirm({"confirm": True})
    assert gateway.value_puts == [(MODE, "absolute")]
    assert done["step_id"] == "switch_programs"


@pytest.mark.parametrize(
    ("change", "error"),
    [
        ({"value": "absolute"}, "switch_program_mode_changed"),
    ],
)
async def test_a_type_changed_elsewhere_is_named_and_nothing_is_sent(
    hass, environment, change, error
):
    from tests.test_switch_program_flow import make_flow

    flow, gateway = make_flow(hass, environment)
    await flow.async_step_switch_programs({"program": f"mode:1:{MODE}"})
    await flow.async_step_switch_program_mode({"target": "absolute"})
    gateway.payloads[MODE].update(change)
    result = await flow.async_step_switch_program_mode_confirm({"confirm": True})
    assert result["errors"] == {"base": error}
    assert gateway.value_puts == []


async def test_the_read_back_failure_is_named(hass, environment):
    from tests.test_switch_program_flow import make_flow

    flow, gateway = make_flow(hass, environment)
    original = gateway.put_value

    async def ignored(gw, path, value):
        gateway.value_puts.append((path, value))

    gateway.client.put_resource_value.side_effect = ignored
    await flow.async_step_switch_programs({"program": f"mode:1:{MODE}"})
    await flow.async_step_switch_program_mode({"target": "absolute"})
    result = await flow.async_step_switch_program_mode_confirm({"confirm": True})
    assert result["errors"] == {"base": "switch_program_mode_not_confirmed"}
    assert gateway.value_puts == [(MODE, "absolute")]
    assert original is not None


async def test_a_capture_with_one_type_offers_no_change(hass, environment):
    """Criterion 1: the K40 capture lists only "level"."""
    from tests.switch_program_helpers import payload
    from tests.test_switch_program_flow import _options, make_flow

    flow, _ = make_flow(
        hass,
        environment,
        **{MODE: payload(MODE) | {"value": "level", "allowedValues": ["level"]}},
    )
    first = await flow.async_step_switch_programs()
    assert not any(
        item["value"].startswith("mode:") for item in _options(first, "program")
    )


@pytest.mark.parametrize("language", ["de", "en"])
async def test_the_texts_exist(hass, enable_custom_integrations, language):
    from homeassistant.helpers.translation import async_get_translations

    from custom_components.bosch_buderus_heating.const import DOMAIN

    options = await async_get_translations(hass, language, "options", {DOMAIN})
    prefix = f"component.{DOMAIN}.options."
    for key in (
        "step.switch_program_mode.description",
        "step.switch_program_mode_confirm.description",
        "step.switch_program_mode_confirm.data.confirm",
        "error.switch_program_mode_changed",
        "error.switch_program_mode_not_confirmed",
        "error.switch_program_mode_confirm_required",
    ):
        assert options[prefix + key]
