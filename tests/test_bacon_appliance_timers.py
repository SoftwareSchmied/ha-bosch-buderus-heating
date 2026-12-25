"""L-38: switch-on, switch-off and laundry end times of purifiers and
dehumidifiers."""

import asyncio
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import entity_registry as er

from custom_components.bosch_buderus_heating.bacon import appliance_timers, rac_timers
from custom_components.bosch_buderus_heating.bacon.appliance_timers import (
    BaconTimerMinutes,
    BaconTimerTime,
    track_timers,
)
from custom_components.bosch_buderus_heating.const import DOMAIN
from tests.test_bacon_dhw import responding
from tests.test_bacon_dry import configured as dry
from tests.test_bacon_ha import entry
from tests.test_bacon_purifier import configured as purifier
from tests.test_bacon_session import emit

ROOT = "custom_components.bosch_buderus_heating"
# A time 30 seconds after a full minute.
NOW = 1_800_000_030
MINUTE = 60


@pytest.fixture(autouse=True)
def clock(monkeypatch):
    monkeypatch.setattr(rac_timers, "now", lambda: NOW)


def scope():
    return SimpleNamespace(async_on_unload=lambda item: None)


def declare(account, data, field, meta):
    data["metadata"]["shadows"]["state"][field] = meta
    emit(account, "topics/meta", data["metadata"])


def report(account, data, **values):
    data["shadow"]["version"] += 1
    data["shadow"]["state"]["reported"].update(values)
    emit(account, "shadows/state/get/accepted", data["shadow"])


def entities(account, platform):
    added = []
    track_timers(scope(), account, added.extend, platform)
    return {e.unique_id.rsplit(":", 1)[1]: e for e in added}


def test_entities_follow_the_declared_fields():
    account, _dry, data = dry()
    assert set(entities(account, "sensor")) == {"dry_laundry_end"}
    assert set(entities(account, "number")) == {"dry_laundry_end_in"}
    declare(account, data, "onTimestamp", {"ro": True})
    declare(account, data, "offTimestamp", {"ro": False, "step": 60})
    assert set(entities(account, "sensor")) == {
        "dry_switch_on_time",
        "dry_switch_off_time",
        "dry_laundry_end",
    }
    # A read-only switch-on time is shown, never set.
    assert set(entities(account, "number")) == {
        "dry_switch_off_in",
        "dry_laundry_end_in",
    }
    numbers = entities(account, "number")
    assert numbers["dry_laundry_end_in"].entity_registry_enabled_default
    assert numbers["dry_laundry_end_in"].translation_key == "bacon_dry_laundry_end_in"


def test_purifier_entities_start_disabled():
    account, _fan, data = purifier()
    assert entities(account, "sensor") == {}
    declare(account, data, "offTimestamp", {"ro": False})
    sensors, numbers = entities(account, "sensor"), entities(account, "number")
    assert set(sensors) == {"purifier_switch_off_time"}
    assert set(numbers) == {"purifier_switch_off_in"}
    assert not sensors["purifier_switch_off_time"].entity_registry_enabled_default
    assert not numbers["purifier_switch_off_in"].entity_registry_enabled_default
    assert numbers["purifier_switch_off_in"].native_min_value == 0


def test_other_families_get_no_timer():
    from tests.test_bacon_softener import configured as softener

    account, _salt, data = softener()
    data["metadata"]["shadows"]["state"]["onTimestamp"] = {"ro": False}
    emit(account, "topics/meta", data["metadata"])
    assert entities(account, "sensor") == entities(account, "number") == {}


@pytest.mark.parametrize(
    "meta,settable",
    [
        ({"ro": False}, True),
        ({"ro": False, "step": 60}, True),
        ({"ro": False, "step": 30}, False),
        ({"ro": False, "step": 60.0}, False),
        ({"ro": True}, False),
        ({}, False),
    ],
)
def test_settable(meta, settable):
    account, _dry, data = dry()
    declare(account, data, "laundryModeTimestamp", meta)
    device = account.devices["serial-A"]
    assert appliance_timers.settable(device, "laundryModeTimestamp") is settable


@pytest.mark.parametrize("value", [-1, 4_200_000_000, 1.5, "60", None, True])
def test_an_invalid_time_is_not_shown_and_not_settable(value):
    account, _dry, data = dry()
    report(account, data, laundryModeTimestamp=value)
    device = account.devices["serial-A"]
    assert appliance_timers.stored(device, "laundryModeTimestamp") is None
    assert not appliance_timers.settable(device, "laundryModeTimestamp")
    assert appliance_timers.remaining_minutes(device, "laundryModeTimestamp") is None
    sensor = BaconTimerTime(account, "serial-A", "laundry_end", "laundryModeTimestamp")
    assert not sensor.available and sensor.native_value is None


def test_shown_times_and_remaining_minutes():
    account, _dry, data = dry()
    sensor = BaconTimerTime(account, "serial-A", "laundry_end", "laundryModeTimestamp")
    number = BaconTimerMinutes(
        account, "serial-A", "laundry_end_in", "laundryModeTimestamp"
    )
    # 0 is no time.
    assert sensor.available and sensor.native_value is None
    assert number.native_value == 0 and number.native_min_value == 1
    report(account, data, laundryModeTimestamp=NOW + 90 * MINUTE + 30)
    assert sensor.native_value == datetime.fromtimestamp(NOW + 5430, UTC)
    assert number.native_value == 91
    report(account, data, laundryModeTimestamp=NOW - 10)
    assert number.native_value == 0
    report(account, data, laundryModeTimestamp=NOW + 3 * 24 * 3600)
    assert number.native_value == appliance_timers.MAX_MINUTES


def test_command_rules():
    account, _dry, data = dry()
    declare(account, data, "onTimestamp", {"ro": False})
    declare(account, data, "offTimestamp", {"ro": False})
    device = account.devices["serial-A"]
    model = device.model
    ahead = NOW - 30 + 31 * MINUTE  # minute aligned, 30.5 minutes ahead
    report(account, data, offTimestamp=ahead)
    valid = appliance_timers.command_valid
    assert valid(device, {"laundryModeTimestamp": ahead}, model)
    assert valid(device, {"offTimestamp": 0}, model)
    assert valid(device, {"onTimestamp": ahead + MINUTE}, model)
    for desired in (
        {"laundryModeTimestamp": 0},
        {"laundryModeTimestamp": ahead + 1},
        {"laundryModeTimestamp": NOW - 30},
        {"laundryModeTimestamp": NOW - 30 + (24 * 60 + 2) * MINUTE},
        {"laundryModeTimestamp": True},
        {"laundryModeTimestamp": float(ahead)},
        # Never the minute of the other switching time.
        {"onTimestamp": ahead},
        {"onTimestamp": 0, "offTimestamp": 0},
        {"customTitle": ahead},
        {},
    ):
        assert not valid(device, desired, model), desired
    assert not valid(device, {"laundryModeTimestamp": ahead}, "other model")
    # The other time in the past does not block the minute.
    report(account, data, offTimestamp=NOW - 600)
    assert valid(device, {"onTimestamp": NOW - 630 + 24 * 60 * MINUTE}, model)


async def test_set_the_minutes_from_now():
    account, _dry, data = dry()
    declare(account, data, "onTimestamp", {"ro": False, "step": 60})
    report(account, data, onTimestamp=0)
    writes = responding(account, data)
    laundry = BaconTimerMinutes(
        account, "serial-A", "laundry_end_in", "laundryModeTimestamp"
    )
    switch_on = BaconTimerMinutes(account, "serial-A", "switch_on_in", "onTimestamp")
    await laundry.async_set_native_value(30)
    await switch_on.async_set_native_value(120.0)
    await switch_on.async_set_native_value(0)
    assert writes == [
        {"laundryModeTimestamp": NOW - 30 + 30 * MINUTE},
        {"onTimestamp": NOW - 30 + 120 * MINUTE},
        {"onTimestamp": 0},
    ]
    assert laundry.native_value == 30
    for bad in (0, 1.5, 1441, -1):
        with pytest.raises(ServiceValidationError):
            await laundry.async_set_native_value(bad)
    assert len(writes) == 3


async def test_an_offline_unit_or_read_only_field_sends_nothing():
    account, _dry, data = dry()
    writes = responding(account, data)
    laundry = BaconTimerMinutes(
        account, "serial-A", "laundry_end_in", "laundryModeTimestamp"
    )
    declare(account, data, "laundryModeTimestamp", {"ro": True})
    assert not laundry.available and laundry.native_value is None
    with pytest.raises(ServiceValidationError):
        await laundry.async_set_native_value(30)
    declare(account, data, "laundryModeTimestamp", {"ro": False})
    emit(account, "topics/info", {"timestamp": 9, "online": False})
    with pytest.raises(ServiceValidationError):
        await laundry.async_set_native_value(30)
    assert writes == []


@pytest.mark.parametrize("outcome", ["desired", "reject", "disconnect"])
async def test_an_unconfirmed_time_is_not_sent_again(outcome):
    account, _dry, data = dry()
    writes = responding(account, data, outcome=outcome)
    laundry = BaconTimerMinutes(
        account, "serial-A", "laundry_end_in", "laundryModeTimestamp"
    )
    with pytest.raises(HomeAssistantError) as raised:
        await laundry.async_set_native_value(30)
    assert raised.value.translation_key == "bacon_command_failed"
    sent = {"laundryModeTimestamp": NOW - 30 + 30 * MINUTE}
    withdrawn = outcome == "desired"
    assert writes == [sent] + [{"laundryModeTimestamp": None}] * withdrawn


async def test_a_change_after_the_fresh_read_is_checked_again():
    account, _dry, data = dry()
    laundry = BaconTimerMinutes(
        account, "serial-A", "laundry_end_in", "laundryModeTimestamp"
    )

    def readonly():
        data["metadata"]["shadows"]["state"]["laundryModeTimestamp"] = {"ro": True}
        emit(account, "topics/meta", data["metadata"])

    writes = responding(account, data, after_read=readonly)
    with pytest.raises((HomeAssistantError, ServiceValidationError)):
        await laundry.async_set_native_value(30)
    assert writes == []


@pytest.mark.usefixtures("enable_custom_integrations", "legacy_platform_runtime")
async def test_laundry_end_in_home_assistant(hass):
    config = entry(hass)
    account, fan, data = dry()
    writes = responding(account, data)

    async def wait():
        await asyncio.Event().wait()

    with (
        patch(ROOT + ".BaconAccount", return_value=account),
        patch.object(account, "run", side_effect=wait),
    ):
        assert await hass.config_entries.async_setup(config.entry_id)
        await hass.async_block_till_done()
        registry = er.async_get(hass)
        identity = fan.unique_id.rsplit(":", 1)[0]
        number = registry.async_get_entity_id(
            "number", DOMAIN, identity + ":dry_laundry_end_in"
        )
        sensor = registry.async_get_entity_id(
            "sensor", DOMAIN, identity + ":dry_laundry_end"
        )
        assert hass.states.get(number).state == "0"
        assert hass.states.get(sensor).state == "unknown"
        assert registry.async_get(number).entity_category == "config"
        await hass.services.async_call(
            "number", "set_value", {"entity_id": number, "value": 45}, blocking=True
        )
        await hass.async_block_till_done()
        assert writes == [{"laundryModeTimestamp": NOW - 30 + 45 * MINUTE}]
        assert hass.states.get(number).state == "45"
        assert (
            hass.states.get(sensor).state
            == datetime.fromtimestamp(NOW - 30 + 45 * MINUTE, UTC).isoformat()
        )
        assert await hass.config_entries.async_unload(config.entry_id)
        await hass.async_block_till_done()
