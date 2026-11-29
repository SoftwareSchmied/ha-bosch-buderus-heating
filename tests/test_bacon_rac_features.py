"""P21.2: comfort functions of the additional-cloud air conditioners."""

import asyncio
from unittest.mock import patch

import pytest
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.translation import async_get_translations

from custom_components.bosch_buderus_heating.bacon import rac_features
from custom_components.bosch_buderus_heating.bacon.models import Device, device_key
from custom_components.bosch_buderus_heating.bacon.rac_entities import (
    FEATURE_PREFIX,
    BaconRacFeature,
)
from custom_components.bosch_buderus_heating.const import DOMAIN
from tests.test_bacon_dhw import responding
from tests.test_bacon_ha import entry
from tests.test_bacon_rac import configured, update
from tests.test_bacon_session import emit

ROOT = "custom_components.bosch_buderus_heating"
FEATURES = {
    "ionizerEnabled": True,
    "sleepEnabled": False,
    "childLockEnabled": False,
    "ecoEnabled": True,
    "fooBarEnabled": True,
}


def declare(account, data, ro, *fields):
    state = data["metadata"]["shadows"]["state"]
    for field in fields:
        state[field] = {"ro": ro}
    emit(account, "topics/meta", data["metadata"])


def with_features(ro=False, reported=None):
    reported = dict(FEATURES if reported is None else reported)
    account, climate, data = configured()
    declare(account, data, ro, *reported)
    update(account, data, **reported)
    return account, climate, data


def drop(account, data, *fields):
    """The unit leaves the fields out of its state (switched off)."""
    data["shadow"]["version"] += 1
    for field in fields:
        data["shadow"]["state"]["reported"].pop(field)
    emit(account, "shadows/state/get/accepted", data["shadow"])


# ------------------------------------------------------------ the contract


def test_offered_functions_are_writable_boolean_enabled_fields():
    account, _, data = with_features(
        reported={**FEATURES, "brokenEnabled": "yes", "XEnabled": True}
    )
    declare(account, data, False, "brokenEnabled", "XEnabled")
    device = account.devices["serial-A"]
    # Power and swing belong to the climate entity; a text value is no switch.
    assert rac_features.offered(device) == tuple(sorted(FEATURES))
    for field in ("powerEnabled", "vSwingEnabled", "hSwingEnabled", "XEnabled"):
        assert not rac_features.is_feature(field)
    declare(account, data, True, "sleepEnabled")
    assert "sleepEnabled" not in rac_features.offered(device)
    # Declared without "ro" is read-only.
    data["metadata"]["shadows"]["state"]["ionizerEnabled"] = {}
    emit(account, "topics/meta", data["metadata"])
    assert "ionizerEnabled" not in rac_features.offered(device)
    assert rac_features.offered(Device("serial-Z")) == ()


@pytest.mark.parametrize(
    "field,name",
    [
        ("breezeAwayEnabled", "Breeze away"),
        ("fooBarEnabled", "Foo bar"),
        ("turboEnabled", "Turbo"),
        ("savePlus2Enabled", "Save plus2"),
    ],
)
def test_unknown_functions_get_a_neutral_name(field, name):
    assert rac_features.name(field) == name


def test_commands_carry_one_writable_function():
    account, _, _ = with_features()
    device = account.devices["serial-A"]
    model = device.model
    assert rac_features.command_valid(device, {"ionizerEnabled": False}, model)
    for desired in (
        {},
        {"ionizerEnabled": False, "sleepEnabled": True},
        {"ionizerEnabled": "off"},
        {"powerEnabled": False},
        {"unknownEnabled": True},
    ):
        assert not rac_features.command_valid(device, desired, model)
    assert not rac_features.command_valid(device, {"sleepEnabled": True}, "other")


# ------------------------------------------------------------ the switch


async def test_a_change_sends_one_command_and_needs_the_reported_state():
    account, climate, data = with_features()
    writes = responding(account, data)
    switch = BaconRacFeature(account, "serial-A", "ionizerEnabled")
    assert switch.unique_id.endswith(":" + FEATURE_PREFIX + "ionizerEnabled")
    assert switch.translation_key == "bacon_rac_ionizer"
    # X67: a known function is enabled by default.
    assert switch.entity_registry_enabled_default
    assert switch.available and switch.is_on is True
    assert switch.extra_state_attributes == {"writable": True}
    await switch.async_turn_off()
    assert writes == [{"ionizerEnabled": False}]
    assert switch.is_on is False
    # Eco as a switch and as the climate preset read the same field.
    eco = BaconRacFeature(account, "serial-A", "ecoEnabled")
    assert climate.preset_mode == "eco"
    await eco.async_turn_off()
    assert writes[-1] == {"ecoEnabled": False}
    assert climate.preset_mode == "none" and eco.is_on is False


@pytest.mark.parametrize("outcome", ["desired", "reject"])
async def test_an_unconfirmed_change_is_not_sent_again(outcome):
    account, _, data = with_features()
    writes = responding(account, data, outcome=outcome)
    switch = BaconRacFeature(account, "serial-A", "sleepEnabled")
    with pytest.raises(HomeAssistantError) as raised:
        await switch.async_turn_on()
    assert raised.value.translation_key == "bacon_command_failed"
    # X70: the open field is taken back once (not after a rejection).
    withdrawn = outcome == "desired"
    assert writes == [{"sleepEnabled": True}] + [{"sleepEnabled": None}] * withdrawn


async def test_read_only_functions_are_shown_and_never_written():
    account, _, data = with_features(ro=True)
    writes = responding(account, data)
    switch = BaconRacFeature(account, "serial-A", "ionizerEnabled")
    assert switch.available and switch.is_on is True
    assert switch.extra_state_attributes == {"writable": False}
    with pytest.raises(ServiceValidationError) as raised:
        await switch.async_turn_off()
    assert raised.value.translation_key == "bacon_rac_feature_read_only"
    assert writes == []
    account._mqtt.publish.assert_not_awaited()


async def test_a_function_that_turns_read_only_before_the_command_is_not_sent():
    account, _, data = with_features()

    def lock():
        declare(account, data, True, "ionizerEnabled")

    writes = responding(account, data, after_read=lock)
    switch = BaconRacFeature(account, "serial-A", "ionizerEnabled")
    with pytest.raises(HomeAssistantError) as raised:
        await switch.async_turn_off()
    assert raised.value.translation_key == "bacon_command_failed"
    assert writes == []


def test_a_missing_function_makes_the_switch_unavailable():
    account, _, data = with_features()
    switch = BaconRacFeature(account, "serial-A", "sleepEnabled")
    assert switch.available
    drop(account, data, "sleepEnabled")
    assert not switch.available and switch.is_on is None
    assert switch.extra_state_attributes is None
    unknown = BaconRacFeature(account, "serial-A", "fooBarEnabled")
    assert unknown.name == "Foo bar" and unknown.translation_key is None
    assert BaconRacFeature(account, "serial-A", "childLockEnabled").entity_category


# ------------------------------------------------------------ Home Assistant


@pytest.mark.usefixtures("enable_custom_integrations")
@pytest.mark.usefixtures("legacy_platform_runtime")
async def test_switches_in_home_assistant_stay_while_the_unit_is_off(hass):
    config = entry(hass)
    account, _, data = with_features()
    writes = responding(account, data)
    registry = er.async_get(hass)
    identity = device_key("account-A", "serial-A")

    def unique(field):
        return identity + ":" + FEATURE_PREFIX + field

    # A switch the user enabled earlier, and one of a function that the unit
    # does not report right now.
    for field in ("ionizerEnabled", "turboModeEnabled"):
        registry.async_get_or_create("switch", DOMAIN, unique(field))

    async def wait():
        await asyncio.Event().wait()

    with (
        patch(ROOT + ".BaconAccount", return_value=account),
        patch.object(account, "run", side_effect=wait),
    ):
        assert await hass.config_entries.async_setup(config.entry_id)
        await hass.async_block_till_done()
        ionizer = registry.async_get_entity_id(
            "switch", DOMAIN, unique("ionizerEnabled")
        )
        state = hass.states.get(ionizer)
        assert state.state == "on" and state.attributes["writable"] is True
        restored = registry.async_get_entity_id(
            "switch", DOMAIN, unique("turboModeEnabled")
        )
        assert hass.states.get(restored).state == "unavailable"
        # X67: a known function is enabled, an unknown one stays disabled.
        for field, disabled in (
            ("sleepEnabled", None),
            ("childLockEnabled", None),
            ("ecoEnabled", None),
            ("fooBarEnabled", er.RegistryEntryDisabler.INTEGRATION),
        ):
            created = registry.async_get(
                registry.async_get_entity_id("switch", DOMAIN, unique(field))
            )
            assert created.disabled_by == disabled, field
        assert (
            registry.async_get(
                registry.async_get_entity_id("switch", DOMAIN, unique("fooBarEnabled"))
            ).original_name
            == "Foo bar"
        )
        for field in ("powerEnabled", "vSwingEnabled", "hSwingEnabled"):
            assert registry.async_get_entity_id("switch", DOMAIN, unique(field)) is None

        await hass.services.async_call(
            "switch", "turn_off", {"entity_id": ionizer}, blocking=True
        )
        assert writes == [{"ionizerEnabled": False}]

        # Switched off: the unit declares the functions read-only.
        declare(account, data, True, *FEATURES)
        update(account, data, powerEnabled=False)
        await hass.async_block_till_done()
        state = hass.states.get(ionizer)
        assert state.state == "off" and state.attributes["writable"] is False
        with pytest.raises(ServiceValidationError):
            await hass.services.async_call(
                "switch", "turn_on", {"entity_id": ionizer}, blocking=True
            )
        assert writes == [{"ionizerEnabled": False}]

        # Some units leave the functions out while off; the switches stay.
        drop(account, data, *FEATURES)
        assert await hass.config_entries.async_unload(config.entry_id)
        await hass.async_block_till_done()
        assert await hass.config_entries.async_setup(config.entry_id)
        await hass.async_block_till_done()
        assert hass.states.get(ionizer).state == "unavailable"
        assert registry.async_get_entity_id("switch", DOMAIN, unique("ionizerEnabled"))

        for locale, expected in (("de", "Ionisator"), ("en", "Advanced ionizer")):
            texts = await async_get_translations(hass, locale, "entity", {DOMAIN})
            key = "component." + DOMAIN + ".entity.switch.bacon_rac_ionizer.name"
            assert texts[key] == expected
            texts = await async_get_translations(hass, locale, "exceptions", {DOMAIN})
            assert texts[
                "component."
                + DOMAIN
                + ".exceptions.bacon_rac_feature_read_only.message"
            ]
        assert await hass.config_entries.async_unload(config.entry_id)
        await hass.async_block_till_done()
