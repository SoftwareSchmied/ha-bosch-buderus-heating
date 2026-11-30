"""P12.7: the automatic absence (smart function) of a ConnectKey gateway.

``/heatSources/smartFunction/enabled`` becomes a switch over exactly "on" and
"off" as text, disabled by default, only while the gateway reports it as
writable. Each write reads the leaf first, sends one PUT and reads it back.
Expected, untested on a real installation.
"""

from dataclasses import replace

import pytest
from homeassistant.const import EntityCategory
from homeassistant.exceptions import HomeAssistantError

from custom_components.bosch_buderus_heating.pointt import (
    RequestTimeout,
    Resource,
    ResourceError,
    ResourceMetadata,
)
from custom_components.bosch_buderus_heating.resource_catalog import (
    PollGroup,
    poll_group,
)
from custom_components.bosch_buderus_heating.select import (
    async_setup_entry as setup_selects,
)
from custom_components.bosch_buderus_heating.switch import (
    async_setup_entry as setup_switches,
)
from custom_components.bosch_buderus_heating.writes import (
    RRC_CONTEXT,
    SMART_FUNCTION_POLICY,
    STRING_SWITCH_POLICIES,
    assess_control,
)
from tests.test_dynamic_controls import environment, snapshots  # noqa: F401

PATH = "/heatSources/smartFunction/enabled"


def smart(value="off", *, options=(), kind="stringValue", writable=True):
    return Resource(
        path=PATH,
        value=value,
        has_value=True,
        metadata=ResourceMetadata(
            resource_type=kind,
            writable=writable,
            allowed_values=options,
            # Without allowedValues the current value must be on or off.
            allowed_values_missing=not options,
        ),
    )


async def added_entities(hass, entry, setup):
    added = []
    await setup(hass, entry, added.extend)
    return added


def test_the_policy_is_an_enabled_text_switch():
    assert SMART_FUNCTION_POLICY in STRING_SWITCH_POLICIES
    assessment = assess_control(smart())
    assert assessment.eligible, assessment.rejection_reason
    assert assessment.policy is SMART_FUNCTION_POLICY
    assert assessment.supports_switch
    # X67: enabled by default.
    assert assessment.enabled_by_default is True
    # The same leaf below a room controller: the same switch.
    assert assess_control(smart(), RRC_CONTEXT).policy is SMART_FUNCTION_POLICY
    # The configuration cadence, as before.
    assert poll_group(smart()) is PollGroup.CONTROL


@pytest.mark.parametrize("options", [(), ("on", "off"), ("off", "on")])
async def test_the_switch_reads_off_and_switches_on_once(
    hass,
    environment,  # noqa: F811
    options,
):
    coordinator, client, entry = environment
    current = smart("off", options=options)
    coordinator.data = snapshots(current)
    (switch,) = await added_entities(hass, entry, setup_switches)
    assert await added_entities(hass, entry, setup_selects) == []
    description = switch.entity_description
    assert description.write_policy is SMART_FUNCTION_POLICY
    assert description.translation_key == "smart_function_enabled"
    assert description.entity_registry_enabled_default is True
    assert description.entity_category is EntityCategory.CONFIG
    assert (
        switch.unique_id
        == "synthetic-gateway:heatSources:smartFunction:enabled:control"
    )
    assert switch.is_on is False
    # Read first, then one PUT, then the read-back.
    client.get_resource.side_effect = [current, replace(current, value="on")]
    await switch.async_turn_on()
    client.put_resource_value.assert_awaited_once_with("synthetic-gateway", PATH, "on")
    assert client.get_resource.await_count == 2
    assert switch.is_on is True


@pytest.mark.parametrize(
    "resource",
    [
        # Not like the app: a boolean, other words, more or fewer values.
        smart(True, kind="booleanValue"),
        smart("on", kind="booleanValue"),
        smart("true"),
        smart("on", options=("on", "off", "auto")),
        smart("on", options=("on",)),
        smart("ON"),
        # Not writable.
        smart("on", writable=False),
    ],
    ids=[
        "boolean",
        "boolean_type",
        "true",
        "extra_value",
        "one_value",
        "upper_case",
        "read_only",
    ],
)
async def test_no_switch_in_another_shape_or_read_only(
    hass,
    environment,  # noqa: F811
    resource,
):
    coordinator, _, entry = environment
    coordinator.data = snapshots(resource)
    assert await added_entities(hass, entry, setup_switches) == []
    assert await added_entities(hass, entry, setup_selects) == []


async def test_a_read_back_with_the_old_value_is_an_error(
    hass,
    environment,  # noqa: F811
):
    coordinator, client, entry = environment
    current = smart("off")
    coordinator.data = snapshots(current)
    (switch,) = await added_entities(hass, entry, setup_switches)
    client.get_resource.side_effect = None
    client.get_resource.return_value = current
    with pytest.raises(HomeAssistantError):
        await switch.async_turn_on()
    client.put_resource_value.assert_awaited_once_with("synthetic-gateway", PATH, "on")
    assert switch.is_on is False


@pytest.mark.parametrize(
    "error", [ResourceError(PATH, 403), ResourceError(PATH, 400), RequestTimeout()]
)
async def test_a_refused_or_lost_write_is_sent_once(
    hass,
    environment,  # noqa: F811
    error,
):
    coordinator, client, entry = environment
    current = smart("off")
    coordinator.data = snapshots(current)
    (switch,) = await added_entities(hass, entry, setup_switches)
    client.get_resource.side_effect = None
    client.get_resource.return_value = current
    client.put_resource_value.side_effect = error
    with pytest.raises(HomeAssistantError):
        await switch.async_turn_on()
    client.put_resource_value.assert_awaited_once_with("synthetic-gateway", PATH, "on")
    assert switch.is_on is False
