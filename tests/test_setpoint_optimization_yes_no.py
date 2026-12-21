"""L-04: the setpoint optimization of a circuit over "yes" and "no".

A gateway that advertises exactly the values ``yes`` and ``no`` for
``setpointOptimization`` (instead of ``on`` and ``off``) gets the same
switch: ``yes`` is on, and the advertised value is written, read fresh,
sent once and read back. Any other list keeps no control. Synthetic
values; expected, untested on a real installation.
"""

from __future__ import annotations

import pytest
from homeassistant.exceptions import HomeAssistantError

from custom_components.bosch_buderus_heating import hc_controls_extra as extra
from custom_components.bosch_buderus_heating.pointt import (
    RateLimited,
    RequestTimeout,
    ResourceForbidden,
    ResourceNotFound,
    ServiceUnavailable,
)
from custom_components.bosch_buderus_heating.writes import RRC_CONTEXT, assess_control
from tests.circuit_control_helpers import Cloud, coordinator_for
from tests.test_hc_controls_extra import (
    SETPOINT_OPTIMIZATION,
    _plant,
    _string,
    _switch_entity,
    _switches,
)


def _yes_no(value: str = "no", allowed: list[str] | None = None) -> dict:
    return _string(
        SETPOINT_OPTIMIZATION, value, ["no", "yes"] if allowed is None else allowed
    )


def test_a_yes_no_list_gives_the_switch() -> None:
    resources = _plant(_yes_no())
    assessment = assess_control(resources[SETPOINT_OPTIMIZATION])
    assert assessment.policy is extra.SETPOINT_OPTIMIZATION_YES_NO_POLICY
    assert assessment.eligible
    description = _switches(resources)[SETPOINT_OPTIMIZATION]
    assert description.write_policy is extra.SETPOINT_OPTIMIZATION_YES_NO_POLICY
    # The same entity as the on/off switch: name, key, enabled.
    assert description.translation_key == "heating_circuit_setpoint_optimization"
    assert (description.on_value, description.off_value) == ("yes", "no")
    assert description.entity_registry_enabled_default is True
    on_off = _switches(_plant(_string(SETPOINT_OPTIMIZATION, "off", ["on", "off"])))
    assert on_off[SETPOINT_OPTIMIZATION].key == description.key


@pytest.mark.parametrize(
    "allowed",
    [
        ["Yes", "No"],
        ["yes"],
        ["yes", "no", "auto"],
        ["yes", "no", "on", "off"],
        ["yes", "yes"],
        [],
    ],
)
def test_any_other_list_gives_no_yes_no_switch(allowed: list[str]) -> None:
    resources = _plant(_yes_no(allowed=allowed))
    assert assess_control(resources[SETPOINT_OPTIMIZATION]).policy is not (
        extra.SETPOINT_OPTIMIZATION_YES_NO_POLICY
    )
    assert SETPOINT_OPTIMIZATION not in _switches(resources)


def test_without_a_list_the_on_off_rule_stays() -> None:
    """No allowedValues key: a current "yes" is no on/off value, no switch."""
    resources = _plant(_string(SETPOINT_OPTIMIZATION, "yes", None))
    assert SETPOINT_OPTIMIZATION not in _switches(resources)
    resources = _plant(_string(SETPOINT_OPTIMIZATION, "on", None))
    assert _switches(resources)[SETPOINT_OPTIMIZATION].write_policy is (
        extra.SETPOINT_OPTIMIZATION_POLICY
    )


def test_not_writable_or_on_a_room_controller_gives_no_switch() -> None:
    resources = _plant(_string(SETPOINT_OPTIMIZATION, "no", ["yes", "no"], writeable=0))
    assert assess_control(resources[SETPOINT_OPTIMIZATION]).rejection_reason == (
        "not_writable"
    )
    resources = _plant(_yes_no())
    assert SETPOINT_OPTIMIZATION not in _switches(resources, RRC_CONTEXT)


def test_the_diagnostics_list_only_foreign_values() -> None:
    resource = _plant(_yes_no())[SETPOINT_OPTIMIZATION]
    assert extra.switch_diagnostics(
        resource, extra.SETPOINT_OPTIMIZATION_YES_NO_POLICY
    ) == {"other_advertised_options": [], "allowed_values_missing": False}


@pytest.mark.parametrize(("current", "sent"), [("no", "yes"), ("yes", "no")])
async def test_the_switch_writes_the_advertised_value_once(
    hass, current: str, sent: str
) -> None:
    coordinator = coordinator_for(hass, _plant(_yes_no(current)))
    cloud = Cloud(coordinator)
    entity = _switch_entity(hass, coordinator, SETPOINT_OPTIMIZATION)
    assert entity.is_on is (current == "yes")
    await (entity.async_turn_on() if sent == "yes" else entity.async_turn_off())
    assert cloud.puts == [(SETPOINT_OPTIMIZATION, sent)]
    assert entity.is_on is (sent == "yes")


async def test_nothing_is_sent_for_the_shown_value(hass) -> None:
    coordinator = coordinator_for(hass, _plant(_yes_no("yes")))
    cloud = Cloud(coordinator)
    entity = _switch_entity(hass, coordinator, SETPOINT_OPTIMIZATION)
    await entity.async_turn_on()
    assert cloud.puts == []


@pytest.mark.parametrize(
    ("failure", "key"),
    [
        (ResourceForbidden(SETPOINT_OPTIMIZATION, 403), "write_refused"),
        (ResourceNotFound(SETPOINT_OPTIMIZATION, 404), "write_refused"),
        (ServiceUnavailable(503), "write_not_confirmed"),
        (RateLimited(60), "write_rate_limited"),
        (RequestTimeout("synthetic"), "write_not_confirmed"),
    ],
)
async def test_a_failed_write_is_never_repeated(hass, failure, key) -> None:
    coordinator = coordinator_for(hass, _plant(_yes_no()))
    cloud = Cloud(coordinator)
    cloud.put_error = failure
    entity = _switch_entity(hass, coordinator, SETPOINT_OPTIMIZATION)
    with pytest.raises(HomeAssistantError) as error:
        await entity.async_turn_on()
    assert error.value.translation_key == key
    assert cloud.puts == [(SETPOINT_OPTIMIZATION, "yes")]


async def test_a_read_back_that_stays_no_is_not_confirmed(hass) -> None:
    coordinator = coordinator_for(hass, _plant(_yes_no()))
    cloud = Cloud(coordinator)
    cloud.stuck[SETPOINT_OPTIMIZATION] = "no"
    entity = _switch_entity(hass, coordinator, SETPOINT_OPTIMIZATION)
    with pytest.raises(HomeAssistantError) as error:
        await entity.async_turn_on()
    assert error.value.translation_key == "write_not_confirmed"
    assert cloud.puts == [(SETPOINT_OPTIMIZATION, "yes")]


async def test_a_list_that_changed_live_is_refused_unsent(hass) -> None:
    coordinator = coordinator_for(hass, _plant(_yes_no()))
    cloud = Cloud(coordinator)
    changed = _plant(_string(SETPOINT_OPTIMIZATION, "no", ["no", "yes", "auto"]))
    cloud.change(
        SETPOINT_OPTIMIZATION, metadata=changed[SETPOINT_OPTIMIZATION].metadata
    )
    entity = _switch_entity(hass, coordinator, SETPOINT_OPTIMIZATION)
    with pytest.raises(HomeAssistantError):
        await entity.async_turn_on()
    assert cloud.puts == []
