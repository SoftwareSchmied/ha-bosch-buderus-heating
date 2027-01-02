"""P18.2: the water softener entities in Home Assistant."""

import asyncio
from unittest.mock import patch

import pytest
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.translation import async_get_translations

from custom_components.bosch_buderus_heating.bacon import softener
from custom_components.bosch_buderus_heating.const import DOMAIN
from tests.test_bacon_ha import entry
from tests.test_bacon_softener import configured

ROOT = "custom_components.bosch_buderus_heating"
NAMES = {
    "en": {
        "sensor.salt_level": "Salt level",
        "sensor.regeneration_enabled": "Regeneration active (raw value)",
        "binary_sensor.regeneration_enabled": "Regeneration active",
        "binary_sensor.low_salt": "Low salt",
        "binary_sensor.holiday": "Holiday mode",
    },
    "de": {
        "sensor.salt_level": "Salzfüllstand",
        "sensor.regeneration_enabled": "Regeneration aktiv (Rohwert)",
        "binary_sensor.regeneration_enabled": "Regeneration aktiv",
        "binary_sensor.low_salt": "Salzvorrat niedrig",
        "binary_sensor.holiday": "Urlaubsmodus",
    },
}


@pytest.mark.usefixtures("enable_custom_integrations", "legacy_platform_runtime")
@pytest.mark.parametrize("language", ["de", "en"])
async def test_softener_entities_in_home_assistant(hass, language):
    hass.config.language = language
    config = entry(hass)
    account, salt, _data = configured("we_800i")

    async def wait():
        await asyncio.Event().wait()

    with (
        patch(ROOT + ".BaconAccount", return_value=account),
        patch.object(account, "run", side_effect=wait),
    ):
        assert await hass.config_entries.async_setup(config.entry_id)
        await hass.async_block_till_done()
        registry = er.async_get(hass)
        identity = salt.unique_id.rsplit(":", 1)[0]

        def entity_id(domain, key):
            found = registry.async_get_entity_id(
                domain, DOMAIN, identity + ":softener_" + key
            )
            assert found is not None, key
            return found

        states = {
            key: hass.states.get(entity_id("sensor", key))
            for key in softener.SENSORS
            if key not in ("regeneration_time_of_day", "single_regeneration_days")
            and key != "regeneration_enabled"
        }
        assert states["salt_level"].state == "15"
        assert states["salt_level"].attributes["unit_of_measurement"] == "%"
        assert states["salt_level"].attributes["state_class"] == "measurement"
        assert states["available_water"].attributes["device_class"] == "volume_storage"
        assert states["available_water"].attributes["unit_of_measurement"] == "m³"
        assert states["water_flow"].attributes["device_class"] == "volume_flow_rate"
        total = states["total_water_consumption"]
        assert total.attributes["device_class"] == "water"
        # X97: selectable as water in the Energy dashboard.
        assert total.attributes["state_class"] == "total"
        assert states["days_until_regeneration"].attributes["device_class"] == (
            "duration"
        )
        phase = states["regeneration_phase"]
        assert phase.state == "brine_draw"
        assert phase.attributes["options"] == list(softener.PHASES)
        assert states["regeneration_end"].state == "2027-01-01T00:00:00+00:00"
        alarm = registry.async_get(entity_id("sensor", "salt_alarm_level"))
        assert alarm.entity_category == "diagnostic"
        assert hass.states.get(entity_id("binary_sensor", "low_salt")).state == "on"
        assert hass.states.get(entity_id("binary_sensor", "holiday")).state == "on"
        # R-27: the raw value stays disabled, without a device class.
        raw = registry.async_get(entity_id("sensor", "regeneration_enabled"))
        assert raw.disabled_by == er.RegistryEntryDisabler.INTEGRATION
        assert raw.original_device_class is None
        assert raw.entity_category == "diagnostic"
        assert hass.states.get(raw.entity_id) is None
        # R-27: whether a regeneration runs, enabled, same unique ID suffix
        # on the binary sensor platform.
        running = registry.async_get(entity_id("binary_sensor", "regeneration_enabled"))
        assert running.disabled_by is None
        assert running.original_device_class == "running"
        assert running.entity_category is None
        assert hass.states.get(running.entity_id).state == "off"
        # Undeclared fields of this device have no entity.
        assert not registry.async_get_entity_id(
            "sensor", DOMAIN, identity + ":softener_regeneration_time_of_day"
        )
        devices = {
            registry.async_get(entity_id("sensor", key)).device_id for key in states
        }
        assert len(devices) == 1
        texts = await async_get_translations(hass, language, "entity", {DOMAIN})
        prefix = "component." + DOMAIN + ".entity."
        for key, name in NAMES[language].items():
            platform, field = key.split(".")
            assert texts[f"{prefix}{platform}.bacon_softener_{field}.name"] == name
        assert texts[
            prefix + "sensor.bacon_softener_regeneration_phase.state.brine_draw"
        ] == ("Sole ansaugen" if language == "de" else "Brine draw")
        assert await hass.config_entries.async_unload(config.entry_id)
        await hass.async_block_till_done()
        assert not account._listeners
