"""R-26 and R-27: the controls of the additional-cloud water softeners.

Holiday mode, the salt alert threshold, the days until a single regeneration
and a forced regeneration are written, each alone, only where the unit
declares the field writable; ``regenerationEnabled`` shows a running
regeneration. Synthetic profiles; expected, untested on a real device.
"""

import asyncio
from unittest.mock import patch

import pytest
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import entity_registry as er

from custom_components.bosch_buderus_heating.bacon import softener
from custom_components.bosch_buderus_heating.bacon.softener_entities import (
    BaconSoftenerBinarySensor,
    BaconSoftenerForcedRegeneration,
    BaconSoftenerHoliday,
    BaconSoftenerNumber,
    track_controls,
    track_entities,
)
from custom_components.bosch_buderus_heating.const import DOMAIN
from tests.test_bacon_dhw import responding
from tests.test_bacon_ha import entry
from tests.test_bacon_session import emit
from tests.test_bacon_softener import configured, declare, report

ROOT = "custom_components.bosch_buderus_heating"


def scope():
    return type("Scope", (), {"async_on_unload": lambda self, item: None})()


# ------------------------------------------------------------ R-27


@pytest.mark.parametrize(
    "value,expected",
    [
        (True, True),
        ("true", True),
        (" TRUE ", True),
        (1, True),
        (False, False),
        ("false", False),
        (0, False),
        (2, None),
        (1.0, None),
        ("running", None),
        (None, None),
        ([], None),
    ],
)
def test_regeneration_running_from_every_spelling(value, expected):
    assert softener.running(value) is expected
    account, _entity, data = configured()
    report(account, data, regenerationEnabled=value)
    sensor = BaconSoftenerBinarySensor(account, "serial-A", "regeneration_enabled")
    assert sensor.is_on is expected
    assert sensor.device_class == "running"
    assert sensor.entity_category is None
    assert sensor.entity_registry_enabled_default
    assert sensor.translation_key == "bacon_softener_regeneration_enabled"
    # The same unique ID suffix as the raw value, on its own platform.
    assert sensor.unique_id.endswith(":softener_regeneration_enabled")


def test_an_undeclared_regeneration_field_has_no_state():
    account, _entity, data = configured()
    del data["metadata"]["shadows"]["state"]["regenerationEnabled"]
    emit(account, "topics/meta", data["metadata"])
    assert softener.regeneration_running(account.devices["serial-A"]) is None


# ------------------------------------------------------------ the contract


def test_declared_limits_of_the_numbers():
    account, _entity, _data = configured()
    device = account.devices["serial-A"]
    salt = softener.number_range(device, "lowSaltAlarmLevel")
    days = softener.number_range(device, "daysUntilSingleRegeneration")
    assert (salt.minimum, salt.maximum, salt.step) == (0, 100, 1)
    assert (days.minimum, days.maximum, days.step) == (0, 30, 1)
    assert softener.number_value(device, "lowSaltAlarmLevel") == 20


@pytest.mark.parametrize(
    "meta,expected",
    [
        ({"ro": False, "unit": "%", "min": 5, "max": 50}, (5, 50, 1)),
        ({"ro": False, "min": 5.0, "max": 50.0, "step": 5}, (5, 50, 5)),
        ({"ro": False, "unit": "%", "min": 0, "max": 52, "step": 5}, (0, 50, 5)),
        # Missing or malformed limits leave no control.
        ({"ro": False, "unit": "%", "min": 5}, None),
        ({"ro": False, "unit": "%", "max": 50}, None),
        ({"ro": False, "unit": "%", "min": 5.5, "max": 50}, None),
        ({"ro": False, "unit": "%", "min": -5, "max": 50}, None),
        ({"ro": False, "unit": "%", "min": 0, "max": 150}, None),
        ({"ro": False, "unit": "%", "min": 50, "max": 50}, None),
        ({"ro": False, "unit": "%", "min": 0, "max": 50, "step": 0}, None),
        ({"ro": False, "unit": "%", "min": True, "max": 50}, None),
        ({"ro": False, "unit": "L", "min": 0, "max": 50}, None),
    ],
)
def test_salt_threshold_limits(meta, expected):
    account, _entity, data = configured()
    declare(account, data, "state", "lowSaltAlarmLevel", meta)
    limits = softener.number_range(account.devices["serial-A"], "lowSaltAlarmLevel")
    got = None if limits is None else (limits.minimum, limits.maximum, limits.step)
    assert got == expected


@pytest.mark.parametrize("unit", [None, "d", "Days", "day"])
def test_day_units(unit):
    account, _entity, data = configured()
    meta = {"ro": False, "min": 1, "max": 15}
    if unit is not None:
        meta["unit"] = unit
    declare(account, data, "state", "daysUntilSingleRegeneration", meta)
    device = account.devices["serial-A"]
    assert softener.number_range(device, "daysUntilSingleRegeneration") is not None
    declare(
        account, data, "state", "daysUntilSingleRegeneration", {**meta, "unit": "h"}
    )
    assert softener.number_range(device, "daysUntilSingleRegeneration") is None


def test_commands_are_one_field_from_fresh_state():
    account, _entity, data = configured()
    report(account, data, regenerationEnabled=False)
    device = account.devices["serial-A"]
    model = device.model
    for desired in (
        {"holidayEnabled": True},
        {"lowSaltAlarmLevel": 30},
        {"daysUntilSingleRegeneration": 7},
        {"regenerationEnabled": True},
    ):
        assert softener.command_valid(device, desired, model), desired
    for desired in (
        {"holidayEnabled": "on"},
        {"lowSaltAlarmLevel": 30.5},
        {"lowSaltAlarmLevel": 101},
        {"daysUntilSingleRegeneration": 31},
        {"regenerationEnabled": False},
        {"regenerationTimeOfDay": 60},
        {"customTitle": "x"},
        {"holidayEnabled": True, "lowSaltAlarmLevel": 30},
        {},
    ):
        assert not softener.command_valid(device, desired, model), desired
    assert not softener.command_valid(device, {"holidayEnabled": True}, "other")
    # While a regeneration runs, holiday mode and a new one are refused.
    report(account, data, regenerationEnabled=True)
    assert not softener.command_valid(device, {"holidayEnabled": True}, model)
    assert not softener.command_valid(device, {"regenerationEnabled": True}, model)
    assert softener.command_valid(device, {"lowSaltAlarmLevel": 30}, model)


@pytest.mark.parametrize(
    "field", ["holidayEnabled", "lowSaltAlarmLevel", "regenerationEnabled"]
)
def test_a_read_only_field_is_no_control(field):
    account, _entity, data = configured()
    meta = dict(data["metadata"]["shadows"]["state"][field])
    meta["ro"] = True
    declare(account, data, "state", field, meta)
    assert not softener.control_available(account.devices["serial-A"], field)
    meta.pop("ro")
    declare(account, data, "state", field, meta)
    assert not softener.control_available(account.devices["serial-A"], field)


def test_controls_need_a_known_value():
    account, _entity, data = configured()
    device = account.devices["serial-A"]
    report(account, data, holidayEnabled="yes", lowSaltAlarmLevel=200)
    assert not softener.control_available(device, "holidayEnabled")
    assert not softener.control_available(device, "lowSaltAlarmLevel")
    report(account, data, regenerationEnabled="maybe")
    assert not softener.control_available(device, "regenerationEnabled")


# ------------------------------------------------------------ writes


async def test_each_control_sends_one_field_and_waits_for_the_report():
    account, _entity, data = configured()
    report(account, data, regenerationEnabled=False)
    writes = responding(account, data)
    holiday = BaconSoftenerHoliday(account, "serial-A", "holiday_mode")
    threshold = BaconSoftenerNumber(account, "serial-A", "salt_alarm_threshold")
    days = BaconSoftenerNumber(account, "serial-A", "scheduled_regeneration")
    start = BaconSoftenerForcedRegeneration(account, "serial-A", "forced_regeneration")
    assert holiday.available and holiday.is_on is False
    assert holiday.entity_registry_enabled_default
    assert threshold.native_value == 20 and threshold.native_unit_of_measurement == "%"
    assert (threshold.native_min_value, threshold.native_max_value) == (0, 100)
    assert threshold.native_step == 1
    assert days.native_value == 0 and days.native_unit_of_measurement == "d"
    assert not days.entity_registry_enabled_default
    assert not start.entity_registry_enabled_default
    assert start.translation_key == "bacon_softener_forced_regeneration"
    await holiday.async_turn_on()
    await threshold.async_set_native_value(30)
    await days.async_set_native_value(7.0)
    await start.async_press()
    assert writes == [
        {"holidayEnabled": True},
        {"lowSaltAlarmLevel": 30},
        {"daysUntilSingleRegeneration": 7},
        {"regenerationEnabled": True},
    ]
    assert holiday.is_on is True and threshold.native_value == 30
    # The regeneration runs now: holiday mode and a new start are refused
    # before anything is sent.
    for action in (holiday.async_turn_off(), start.async_press()):
        with pytest.raises(ServiceValidationError) as raised:
            await action
        assert raised.value.translation_key == "bacon_softener_regeneration_running"
    with pytest.raises(ServiceValidationError):
        await threshold.async_set_native_value(30.5)
    with pytest.raises(ServiceValidationError):
        await threshold.async_set_native_value(120)
    assert len(writes) == 4


@pytest.mark.parametrize("outcome", ["desired", "reject", "disconnect", "retained"])
async def test_an_unconfirmed_command_is_not_sent_again(outcome):
    account, _entity, data = configured()
    report(account, data, regenerationEnabled=False)
    writes = responding(account, data, outcome=outcome)
    start = BaconSoftenerForcedRegeneration(account, "serial-A", "forced_regeneration")
    with pytest.raises(HomeAssistantError) as raised:
        await start.async_press()
    assert raised.value.translation_key == "bacon_command_failed"
    # X70: an open field is taken back once, never sent again.
    withdrawn = outcome in ("desired", "retained")
    expected = [{"regenerationEnabled": True}]
    assert writes == expected + [{"regenerationEnabled": None}] * withdrawn


async def test_a_control_of_an_offline_unit_sends_nothing():
    account, _entity, data = configured()
    writes = responding(account, data)
    holiday = BaconSoftenerHoliday(account, "serial-A", "holiday_mode")
    emit(account, "topics/info", {"timestamp": 9, "online": False})
    assert not holiday.available and holiday.is_on is None
    with pytest.raises(ServiceValidationError):
        await holiday.async_turn_on()
    assert writes == []


def test_controls_are_added_once_the_field_is_writable():
    account, _entity, data = configured("we_800i")
    added = {"switch": [], "number": [], "button": []}
    for platform, items in added.items():
        track_controls(scope(), account, items.extend, platform)
    # we_800i declares no days until a single regeneration.
    assert [e.key for e in added["number"]] == ["salt_alarm_threshold"]
    assert [e.key for e in added["switch"]] == ["holiday_mode"]
    assert [e.key for e in added["button"]] == ["forced_regeneration"]
    declare(
        account,
        data,
        "state",
        "daysUntilSingleRegeneration",
        {"ro": False, "unit": "d", "min": 1, "max": 15},
    )
    report(account, data, daysUntilSingleRegeneration=3)
    assert [e.key for e in added["number"]] == [
        "salt_alarm_threshold",
        "scheduled_regeneration",
    ]
    report(account, data, holidayEnabled=False)
    assert len(added["switch"]) == 1


# ------------------------------------------------------------ Home Assistant


@pytest.mark.usefixtures("enable_custom_integrations", "legacy_platform_runtime")
async def test_softener_controls_in_home_assistant(hass):
    config = entry(hass)
    account, salt, data = configured("we_800i")
    writes = responding(account, data)
    registry = er.async_get(hass)
    identity = salt.unique_id.rsplit(":", 1)[0]
    registry.async_get_or_create(
        "button", DOMAIN, identity + ":softener_forced_regeneration"
    )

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
                domain, DOMAIN, identity + ":softener_" + key
            )
            assert found is not None, key
            return found

        holiday = entity_id("switch", "holiday_mode")
        threshold = entity_id("number", "salt_alarm_threshold")
        assert hass.states.get(holiday).state == "on"
        state = hass.states.get(threshold)
        assert state.state == "15"
        assert (state.attributes["min"], state.attributes["max"]) == (5, 50)
        assert registry.async_get(holiday).entity_category == "config"
        await hass.services.async_call(
            "switch", "turn_off", {"entity_id": holiday}, blocking=True
        )
        await hass.services.async_call(
            "number", "set_value", {"entity_id": threshold, "value": 25}, blocking=True
        )
        await hass.services.async_call(
            "button",
            "press",
            {"entity_id": entity_id("button", "forced_regeneration")},
            blocking=True,
        )
        assert writes == [
            {"holidayEnabled": False},
            {"lowSaltAlarmLevel": 25},
            {"regenerationEnabled": True},
        ]
        await hass.async_block_till_done()
        running = entity_id("binary_sensor", "regeneration_enabled")
        assert hass.states.get(running).state == "on"
        with pytest.raises(ServiceValidationError):
            await hass.services.async_call(
                "switch", "turn_on", {"entity_id": holiday}, blocking=True
            )
        assert len(writes) == 3
        assert await hass.config_entries.async_unload(config.entry_id)
        await hass.async_block_till_done()


# ------------------------------------------------------------ K-E3


def _track(account, platforms):
    added = {platform: [] for platform in platforms}
    for platform, items in added.items():
        if platform in ("sensor", "binary_sensor"):
            track_entities(scope(), account, items.extend, platform)
        else:
            track_controls(scope(), account, items.extend, platform)
    return {(e.key, platform): e for platform, items in added.items() for e in items}


@pytest.mark.parametrize("controls_first", [False, True])
def test_a_reading_next_to_its_control_says_state(controls_first):
    """Holiday mode and the salt alert threshold are a control and a reading
    of the same value: the reading's name gets "(state)", in either order of
    the platforms; its unique ID stays."""
    account, _entity, _data = configured("we_800i")
    readings, controls = ("sensor", "binary_sensor"), ("switch", "number")
    first, second = (controls, readings) if controls_first else (readings, controls)
    found = {**_track(account, first), **_track(account, second)}
    holiday = found["holiday", "binary_sensor"]
    level = found["salt_alarm_level", "sensor"]
    assert holiday._state_twin and level._state_twin
    assert holiday.unique_id.endswith(":softener_holiday")
    assert level.unique_id.endswith(":softener_salt_alarm_level")
    # Readings without a control of their value keep their name.
    assert not found["salt_level", "sensor"]._state_twin
    assert not found["low_salt", "binary_sensor"]._state_twin


def test_a_field_that_becomes_writable_later_names_its_reading_state():
    """The reading exists first while the field is read only; once the unit
    declares it writable, the control is added and the reading, created
    before, gets "(state)" after its name."""
    account, _entity, data = configured("we_800i")
    declare(account, data, "state", "holidayEnabled", {"ro": True})
    added = {"binary_sensor": [], "switch": []}
    track_entities(scope(), account, added["binary_sensor"].extend, "binary_sensor")
    track_controls(scope(), account, added["switch"].extend, "switch")
    (holiday,) = (e for e in added["binary_sensor"] if e.key == "holiday")
    assert added["switch"] == []
    assert not holiday._state_twin
    declare(account, data, "state", "holidayEnabled", {"ro": False})
    report(account, data, holidayEnabled=True)
    assert [e.key for e in added["switch"]] == ["holiday_mode"]
    assert holiday._state_twin
    assert holiday.unique_id.endswith(":softener_holiday")


def test_a_reading_without_a_writable_field_keeps_its_name():
    account, _entity, data = configured("we_800i")
    declare(account, data, "state", "holidayEnabled", {"ro": True})
    found = _track(account, ("binary_sensor", "switch"))
    assert ("holiday_mode", "switch") not in found
    assert not found["holiday", "binary_sensor"]._state_twin
