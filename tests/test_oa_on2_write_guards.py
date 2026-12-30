"""OA-ON-2-S24 to S26 (ON-2-T3, B-044): the guards of a heating circuit
setting under the Open Web API.

A guard the active access does not deliver (outside the positive list of
the Open Web API, or refused by it) counts as one the plant does not have
where its rule of B-044 releases it (the control type: an installer
setting): the setting is written with its other guards and its own
reading, and the guard is not asked (the Open Web API would refuse it).
A guard the access offers still blocks as under the app: without a current
reading, with constant values, or changed on the gateway since it was
shown, nothing is sent. A lacking guard without such a release still
sends nothing (fail-closed).

Everything is synthetic (the fake cloud of the circuit settings); nothing
here confirms behaviour on a real device.
"""

from __future__ import annotations

from dataclasses import replace

import pytest
from homeassistant.exceptions import ServiceValidationError
from homeassistant.util import dt as dt_util

from custom_components.bosch_buderus_heating import write_service
from custom_components.bosch_buderus_heating.capabilities import (
    GatewayCapabilities,
    ViewCapabilities,
)
from custom_components.bosch_buderus_heating.circuit_control_writes import (
    guards_current,
    write_guards,
)
from custom_components.bosch_buderus_heating.writes import assess_control
from tests.circuit_control_helpers import CONTROL_TYPE, number_entity, select_entity
from tests.test_circuit_older_controls import MANUAL, MODE, _setup
from tests.test_open_web_api_read_cycle import (
    ANSWERED,
    APP_ONLY,
    _Refusals,
    _refusing_coordinator,
)

# The positive list of the Open Web API with and without the control type.
WITH_TYPE = frozenset({MANUAL, MODE, CONTROL_TYPE})
WITHOUT_TYPE = frozenset({MANUAL, MODE})


def _open_web_api(coordinator, paths: frozenset[str]) -> None:
    coordinator.view_capabilities = ViewCapabilities(
        gateway=GatewayCapabilities(paths_read=paths)
    )


def _stale(coordinator, path: str) -> None:
    """Decision A: the reading of a path the Open Web API does not deliver
    stays in the view, unavailable."""
    coordinator.data[path] = replace(coordinator.data[path], available=False)


def _current(coordinator, path: str) -> bool:
    policy = assess_control(coordinator.resources[path]).policy
    return guards_current(coordinator, path, policy)


@pytest.mark.parametrize("lacking", ["outside the list", "refused"])
async def test_oa_on_2_s24_a_guard_the_open_web_api_lacks_counts_as_missing(
    hass, lacking: str
) -> None:
    """OA-ON-2-S24 (S03[A-O]): the control type the Open Web API does not
    deliver keeps neither the manual setpoint nor the operating mode
    unavailable; a change sends the setting read again with nothing else."""
    coordinator, cloud = _setup(hass)
    if lacking == "refused":
        _open_web_api(coordinator, WITH_TYPE)
        coordinator.refuses = lambda path: path == CONTROL_TYPE
    else:
        _open_web_api(coordinator, WITHOUT_TYPE)
    _stale(coordinator, CONTROL_TYPE)
    assert _current(coordinator, MANUAL) and _current(coordinator, MODE)
    policy = assess_control(coordinator.resources[MANUAL]).policy
    assert write_guards(coordinator, MANUAL, policy, include_target=False) == ()
    await number_entity(hass, coordinator, MANUAL).async_set_native_value(22)
    await select_entity(hass, coordinator, MODE).async_select_option("auto")
    assert cloud.puts == [(MANUAL, 22.0), (MODE, "auto")]
    assert cloud.bulk_calls == [(MANUAL,), (MODE,)]


@pytest.mark.parametrize("access", ["app", "open web api"])
async def test_oa_on_2_s25_an_offered_guard_still_blocks(hass, access: str) -> None:
    """OA-ON-2-S25: under the app and under an Open Web API that offers the
    control type, the guard blocks as before: without a current reading
    the controls are unavailable and nothing is sent; constant values lock
    them; constant values set on the gateway since they were shown send
    nothing either."""

    def setup(control_type: str = "outdoorTemperature"):
        coordinator, cloud = _setup(hass, control_type)
        if access != "app":
            _open_web_api(coordinator, WITH_TYPE)
        return coordinator, cloud

    coordinator, cloud = setup()
    _stale(coordinator, CONTROL_TYPE)
    assert not _current(coordinator, MANUAL) and not _current(coordinator, MODE)
    with pytest.raises(ServiceValidationError):
        await select_entity(hass, coordinator, MODE).async_select_option("auto")
    assert cloud.puts == [] and cloud.bulk_calls == []

    coordinator, cloud = setup("constants")
    with pytest.raises(ServiceValidationError) as locked:
        await number_entity(hass, coordinator, MANUAL).async_set_native_value(22)
    assert locked.value.translation_key == "circuit_constant_control"
    assert cloud.puts == []

    coordinator, cloud = setup()
    cloud.change(CONTROL_TYPE, value="constants")
    with pytest.raises(ServiceValidationError):
        await number_entity(hass, coordinator, MANUAL).async_set_native_value(22)
    assert cloud.puts == []
    assert set(cloud.bulk_calls[0]) == {MANUAL, CONTROL_TYPE}


async def test_oa_on_2_s26_a_lacking_guard_without_a_release_sends_nothing(
    hass, monkeypatch: pytest.MonkeyPatch
) -> None:
    """OA-ON-2-S26 (B-044, fail-closed): a guard the Open Web API lacks
    counts as missing only where its rule releases it; with a rule that
    blocks, the controls stay unavailable and nothing is sent."""
    rule = write_service.guard_rule(CONTROL_TYPE)
    assert rule is not None and not rule.blocked
    monkeypatch.setattr(
        write_service,
        "MISSING_GUARDS",
        {
            **write_service.MISSING_GUARDS,
            "/heatingCircuits/{hc}/controlType": replace(rule, blocked=True),
        },
    )
    coordinator, cloud = _setup(hass)
    _open_web_api(coordinator, WITHOUT_TYPE)
    assert not _current(coordinator, MANUAL) and not _current(coordinator, MODE)
    with pytest.raises(ServiceValidationError):
        await number_entity(hass, coordinator, MANUAL).async_set_native_value(22)
    assert cloud.puts == [] and cloud.bulk_calls == []


def test_oa_on_2_s27_refuses_sees_the_refusals_kept_over_a_new_start() -> None:
    """OA-ON-2-S27 (ON-2-T4, merge of N12 ae74cb3a, 0f Nr. 33): after a new
    start of Home Assistant (an empty memory, the same inventory) the first
    question of a guard to the source of the Open Web API already sees the
    refusal its inventory kept, before any cycle took it over."""
    refusals = _Refusals()
    refusals.kept[APP_ONLY] = dt_util.utcnow()
    restarted = _refusing_coordinator({APP_ONLY: None, ANSWERED: None}, refusals)
    assert restarted.hass.data == {}
    assert restarted.refuses(APP_ONLY)
    assert not restarted.refuses(ANSWERED)
