"""P21.5: purifier timers and the filter reset (expected, untested on a unit)."""

import asyncio
from unittest.mock import patch

import pytest
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import entity_registry as er

from custom_components.bosch_buderus_heating.bacon import purifier
from custom_components.bosch_buderus_heating.bacon.purifier_entities import (
    BaconPurifierFilterReset,
    BaconPurifierTimer,
)
from custom_components.bosch_buderus_heating.const import DOMAIN
from tests.test_bacon_dhw import responding
from tests.test_bacon_ha import entry
from tests.test_bacon_purifier import configured, update
from tests.test_bacon_session import emit

ROOT = "custom_components.bosch_buderus_heating"
TIMER = {"ro": False, "min": 0, "max": 720, "step": 60}


def with_timers(timer=None, reset=None, **reported):
    account, fan, data = configured()
    state = data["metadata"]["shadows"]["state"]
    for field in ("onTimer", "offTimer"):
        state[field] = dict(TIMER if timer is None else timer)
    state["filterReset"] = {"ro": False} if reset is None else reset
    emit(account, "topics/meta", data["metadata"])
    update(
        account,
        data,
        **{"onTimer": 120, "offTimer": 0, "filterReset": False, **reported},
    )
    return account, fan, data


# ------------------------------------------------------------ the contract


@pytest.mark.parametrize(
    "meta,expected",
    [
        (TIMER, (0, 720, 60)),
        ({**TIMER, "unit": "min"}, (0, 720, 60)),
        ({"ro": False, "max": 720}, (0, 720, 1)),
        ({**TIMER, "max": 750}, (0, 720, 60)),
        ({**TIMER, "unit": "h"}, None),
        ({**TIMER, "max": 1500}, None),
        ({**TIMER, "max": None}, None),
        ({**TIMER, "step": 0}, None),
        ({**TIMER, "min": -60}, None),
        ({**TIMER, "max": 720.0}, None),
    ],
)
def test_declared_timer_limits(meta, expected):
    account, _, _ = with_timers(timer=meta)
    limits = purifier.timer_range(account.devices["serial-A"], "onTimer")
    assert (
        None if limits is None else (limits.minimum, limits.maximum, limits.step)
    ) == expected


def test_commands_for_timers_and_the_filter_reset():
    account, _, _ = with_timers()
    device = account.devices["serial-A"]
    model = device.model
    for desired in ({"onTimer": 180}, {"offTimer": 0}, {"filterReset": True}):
        assert purifier.command_valid(device, desired, model)
    for desired in (
        {"onTimer": 90},
        {"onTimer": 780},
        {"onTimer": False},
        {"onTimer": 60.0},
        {"filterReset": False},
        {"onTimer": 60, "offTimer": 120},
    ):
        assert not purifier.command_valid(device, desired, model)


# ------------------------------------------------------------ timers


async def test_a_timer_sends_one_value_on_the_declared_grid():
    account, _, data = with_timers()
    writes = responding(account, data)
    timer = BaconPurifierTimer(account, "serial-A", "timer_on")
    assert timer.translation_key == "bacon_purifier_timer_on"
    # X67: the timers are enabled by default.
    assert timer.entity_registry_enabled_default
    assert timer.available and timer.native_value == 120
    assert (timer.native_min_value, timer.native_max_value, timer.native_step) == (
        0,
        720,
        60,
    )
    await timer.async_set_native_value(180)
    await timer.async_set_native_value(0)
    assert writes == [{"onTimer": 180}, {"onTimer": 0}]
    for value in (90, 780, -60, 30.5):
        with pytest.raises(ServiceValidationError):
            await timer.async_set_native_value(value)
    assert len(writes) == 2
    # A running timer may report minutes off the grid.
    update(account, data, onTimer=117)
    assert timer.native_value == 117


async def test_an_unconfirmed_timer_is_not_sent_again():
    account, _, data = with_timers()
    writes = responding(account, data, outcome="desired")
    timer = BaconPurifierTimer(account, "serial-A", "timer_off")
    with pytest.raises(HomeAssistantError) as raised:
        await timer.async_set_native_value(60)
    assert raised.value.translation_key == "bacon_command_failed"
    # X70: the open field is taken back once; the command is never repeated.
    assert writes == [{"offTimer": 60}, {"offTimer": None}]


@pytest.mark.parametrize(
    "meta", [{**TIMER, "ro": True}, {"min": 0, "max": 720}, {**TIMER, "unit": "s"}]
)
async def test_a_read_only_or_undeclared_timer_is_unavailable(meta):
    account, _, data = with_timers(timer=meta)
    writes = responding(account, data)
    timer = BaconPurifierTimer(account, "serial-A", "timer_on")
    assert not timer.available and timer.native_value is None
    with pytest.raises(ServiceValidationError):
        await timer.async_set_native_value(60)
    assert writes == []


# ------------------------------------------------------------ filter reset


async def test_the_filter_reset_sends_the_flag_once():
    account, _, data = with_timers()
    writes = responding(account, data)
    button = BaconPurifierFilterReset(account, "serial-A", "filter_reset")
    assert button.translation_key == "bacon_purifier_filter_reset"
    assert not button.entity_registry_enabled_default
    assert button.available
    await button.async_press()
    assert writes == [{"filterReset": True}]
    # X109: also while the unit still reports the flag, a press sends it
    # again and waits until the unit reports it once more.
    assert purifier.reported(button.device, "filterReset") is True
    await button.async_press()
    assert writes == [{"filterReset": True}, {"filterReset": True}]


@pytest.mark.parametrize("outcome", ["retained", "timeout"])
async def test_a_reset_press_needs_a_new_report_of_the_unit(outcome):
    """X109: the flag is already reported as set; a stored answer or no
    answer is no confirmation. The open flag is taken back once and the press
    is not sent again. (The acknowledgement of the cloud alone is covered in
    test_bacon_session.)"""
    account, _, data = with_timers(filterReset=True)
    writes = responding(account, data, outcome=outcome)
    button = BaconPurifierFilterReset(account, "serial-A", "filter_reset")
    with pytest.raises(HomeAssistantError) as raised:
        await button.async_press()
    assert raised.value.translation_key == "bacon_command_failed"
    assert writes == [{"filterReset": True}, {"filterReset": None}]


async def test_other_controls_still_send_nothing_for_a_reported_value():
    """X109: only the command button always sends; a switch, timer or mode
    that is already reported needs no command."""
    account, _, data = with_timers(filterReset=True)
    writes = responding(account, data)
    timer = BaconPurifierTimer(account, "serial-A", "timer_on")
    await timer.async_set_native_value(120)
    assert writes == []


@pytest.mark.parametrize("outcome", ["desired", "reject", "disconnect"])
async def test_an_unconfirmed_filter_reset_is_not_sent_again(outcome):
    account, _, data = with_timers()
    writes = responding(account, data, outcome=outcome)
    button = BaconPurifierFilterReset(account, "serial-A", "filter_reset")
    with pytest.raises(HomeAssistantError):
        await button.async_press()
    # X70: an open flag is taken back once, never after a rejection or
    # without the connection; the flag itself is never sent again.
    withdrawn = outcome == "desired"
    assert writes == [{"filterReset": True}] + [{"filterReset": None}] * withdrawn


@pytest.mark.parametrize("reset,value", [({"ro": True}, False), ({}, False)])
async def test_a_read_only_filter_reset_is_unavailable(reset, value):
    account, _, data = with_timers(reset=reset, filterReset=value)
    writes = responding(account, data)
    button = BaconPurifierFilterReset(account, "serial-A", "filter_reset")
    assert not button.available
    with pytest.raises(ServiceValidationError):
        await button.async_press()
    assert writes == []


def test_a_filter_reset_without_a_reported_flag_is_unavailable():
    account, _, _ = with_timers(filterReset="no")
    assert not BaconPurifierFilterReset(account, "serial-A", "filter_reset").available


# ------------------------------------------------------------ Home Assistant


@pytest.mark.usefixtures("enable_custom_integrations")
@pytest.mark.usefixtures("legacy_platform_runtime")
async def test_timers_and_filter_reset_in_home_assistant(hass):
    config = entry(hass)
    account, fan, data = with_timers()
    writes = responding(account, data)
    registry = er.async_get(hass)
    identity = fan.unique_id.rsplit(":", 1)[0]
    # Enabled earlier by the user; the third stays disabled by default.
    for domain, key in (("number", "timer_on"), ("button", "filter_reset")):
        registry.async_get_or_create(domain, DOMAIN, identity + ":purifier_" + key)

    async def wait():
        await asyncio.Event().wait()

    with (
        patch(ROOT + ".BaconAccount", return_value=account),
        patch.object(account, "run", side_effect=wait),
    ):
        assert await hass.config_entries.async_setup(config.entry_id)
        await hass.async_block_till_done()

        def entity_id(domain, key):
            found = registry.async_get_entity_id(
                domain, DOMAIN, identity + ":purifier_" + key
            )
            assert found is not None
            return found

        timer = entity_id("number", "timer_on")
        state = hass.states.get(timer)
        assert state.state == "120"
        assert state.attributes["unit_of_measurement"] == "min"
        assert state.attributes["step"] == 60 and state.attributes["max"] == 720
        # X67: the timers are enabled by default.
        assert registry.async_get(entity_id("number", "timer_off")).disabled_by is None
        await hass.services.async_call(
            "number", "set_value", {"entity_id": timer, "value": 240}, blocking=True
        )
        await hass.services.async_call(
            "button",
            "press",
            {"entity_id": entity_id("button", "filter_reset")},
            blocking=True,
        )
        assert writes == [{"onTimer": 240}, {"filterReset": True}]
        assert await hass.config_entries.async_unload(config.entry_id)
        await hass.async_block_till_done()
