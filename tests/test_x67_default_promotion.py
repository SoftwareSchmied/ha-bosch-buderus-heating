"""X67, X113: the one-time promotion of defaults on existing installations.

At the first start with this version, the entities of an entry whose unique
ID is on the fixed list and that the integration registered disabled are
enabled once; a marker per entry keeps the round from running again. An
entity the user disabled stays disabled, and with "enable new entities"
switched off nothing is enabled. Every value is synthetic.
"""

from __future__ import annotations

import json
from typing import Any
from unittest.mock import patch

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er

from custom_components.bosch_buderus_heating import default_promotion
from custom_components.bosch_buderus_heating.const import DOMAIN
from custom_components.bosch_buderus_heating.default_promotion import (
    ROUND,
    ROUNDS,
    STORAGE_PREFIX,
    async_promote_defaults,
    promoted,
)
from tests import test_x40_golden as golden
from tests.ha_test_helpers import MockConfigEntry

INTEGRATION = er.RegistryEntryDisabler.INTEGRATION
USER = er.RegistryEntryDisabler.USER

# Everyday controls (X67) and iCom period sensors (X113): promoted.
PROMOTED = (
    ("switch", "gw:heatingCircuits:hc1:boostMode:control"),
    ("number", "gw:heatingCircuits:hc2:boostDuration:control"),
    ("select", "gw:heatingCircuits:hc1:cooling:operationMode:control"),
    ("number", "gw:system:seasonOptimizer:heatingThreshold:control"),
    ("select", "gw:dhwCircuits:dhw1:activeSwitchProgram:control"),
    ("text", "gw:heatingCircuits:hc1:switchPrograms:nameB:control"),
    ("number", "gw:system:silentMode:stopTime:control"),
    ("switch", "gw:heatSources:poolStatus:control"),
    ("select", "gw:heatSources:hybrid:controlStrategy:control"),
    ("switch", "gw:system:variableTariff:dhw:optimization:control"),
    ("select", "gw:heatingCircuits:hc1:operationMode:control"),
    ("number", "gw:heatingCircuits:hc1:temperatureLevels:exception:control"),
    ("number", "gw:dhwCircuits:dhw1:dhwSpLevels:comfort:control"),
    ("number", "gw:dhwCircuits:dhw1:extraDhw:time:control"),
    ("number", "gw:dhwCircuits:dhw1:manualSetpoint:control"),
    ("switch", "gw:dhwCircuits:dhw1:recirculation:enabled:control"),
    ("number", "gw:swCircuits:sc1:sensor:saltLevelAlarm:control"),
    ("switch", "gw:system:fireplace:enabled:control"),
    ("switch", "gw:devices:device3:etrv:childLock:enabled:control"),
    ("number", "gw:heatingCircuits:hc1:suWiThreshold:control"),
    ("number", "gw:heatSources:hybrid:lowNoise:shortcut:duration"),
    ("switch", "gw:airConditioning:sleepMode"),
    ("button", "gw:airConditioning:switchPrograms:temporarySetting:enabled"),
    ("switch", "bacon:" + "a" * 64 + ":rac_feature_ionizerEnabled"),
    ("number", "bacon:" + "b" * 64 + ":purifier_timer_off"),
    ("button", "gw:wallbox:cp0:pause_charging"),
    ("select", "gw:wallbox:cp0:charging_mode"),
    (
        "sensor",
        "gw:recordings:heatSources:total:energyMonitoring:compressor:yesterday",
    ),
    (
        "sensor",
        "gw:recordings:heatSources:total:energyMonitoring:environmentalEnergy:"
        "current_year:calculated",
    ),
)
# Installer, expert and safety settings and unclear ones: never promoted.
KEPT = (
    ("number", "gw:heatingCircuits:hc1:maxFlowTemp:control"),
    ("switch", "gw:heatingCircuits:hc1:openWindowDetection:enabled:control"),
    ("number", "gw:system:energyTariff:electricity:control"),
    ("number", "gw:system:variableTariff:ch:midPriceSetpoint:control"),
    ("switch", "gw:system:variableTariff:dhw:highPriceEnable:control"),
    ("select", "gw:system:variableTariff:tariffId:control"),
    ("switch", "gw:system:appliance:enabled:control"),
    ("switch", "gw:dhwCircuits:dhw1:safetyTemperature:control"),
    ("select", "gw:system:systemOfUnits:control"),
    ("button", "gw:swCircuits:sc1:regeneration:enabled:start"),
    ("number", "gw:heatingCircuits:hc1:heatCurveMax:control"),
    ("number", "gw:heatingCircuits:hc1:nightThreshold:control"),
    ("select", "gw:heatingCircuits:hc1:control:control"),
    ("switch", "gw:system:hydraulicBalancing:enabled:control"),
    ("switch", "gw:devices:device11:repeater:enabled:control"),
    ("switch", "gw:pv:enable"),
    ("switch", "bacon:" + "a" * 64 + ":rac_feature_turboModeEnabled"),
    ("button", "bacon:" + "b" * 64 + ":purifier_filter_reset"),
    ("switch", "gw:wallbox:cp0:locked"),
    ("number", "gw:wallbox:cp0:power_limit"),
    ("text", "gw:heatingCircuits:hc1:name:control"),
    ("number", "gw:ventilation:zone1:filter:maxRunTime:control"),
    # The platform belongs to the pattern: a reading of a control stays.
    ("sensor", "gw:heatingCircuits:hc1:boostMode"),
    ("binary_sensor", "gw:airConditioning:sleepMode"),
    (
        "sensor",
        "gw:recordings:heatSources:total:energyMonitoring:environmentalEnergy:"
        "yesterday",
    ),
)


@pytest.mark.parametrize(("platform", "unique_id"), PROMOTED)
def test_the_listed_groups_are_promoted(platform: str, unique_id: str) -> None:
    assert promoted(platform, unique_id)


@pytest.mark.parametrize(("platform", "unique_id"), KEPT)
def test_installer_and_expert_settings_are_never_promoted(
    platform: str, unique_id: str
) -> None:
    assert not promoted(platform, unique_id)


def _entry(hass: HomeAssistant, **kwargs: Any) -> MockConfigEntry:
    entry = MockConfigEntry(domain=DOMAIN, **kwargs)
    entry.add_to_hass(hass)
    return entry


def _register(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    platform: str,
    unique_id: str,
    disabled_by: er.RegistryEntryDisabler | None,
) -> str:
    registry = er.async_get(hass)
    return registry.async_get_or_create(
        platform, DOMAIN, unique_id, config_entry=entry, disabled_by=disabled_by
    ).entity_id


def _disabled(hass: HomeAssistant, entity_id: str) -> er.RegistryEntryDisabler | None:
    entity = er.async_get(hass).async_get(entity_id)
    assert entity is not None
    return entity.disabled_by


async def test_only_entries_the_integration_disabled_are_enabled(
    hass: HomeAssistant, hass_storage: dict[str, Any]
) -> None:
    entry = _entry(hass)
    other = _entry(hass)
    promote = _register(hass, entry, *PROMOTED[0], INTEGRATION)
    by_user = _register(hass, entry, *PROMOTED[1], USER)
    kept = _register(hass, entry, *KEPT[0], INTEGRATION)
    elsewhere = _register(
        hass, other, "switch", "gw2:heatingCircuits:hc1:boostMode:control", INTEGRATION
    )
    await async_promote_defaults(hass, entry)
    assert _disabled(hass, promote) is None
    assert _disabled(hass, by_user) is USER
    assert _disabled(hass, kept) is INTEGRATION
    # Another entry has a round of its own.
    assert _disabled(hass, elsewhere) is INTEGRATION
    assert hass_storage[STORAGE_PREFIX + entry.entry_id]["data"] == {
        "rounds": sorted(ROUNDS)
    }
    assert STORAGE_PREFIX + other.entry_id not in hass_storage


async def test_the_round_runs_once_per_entry(
    hass: HomeAssistant, hass_storage: dict[str, Any]
) -> None:
    entry = _entry(hass)
    entity_id = _register(hass, entry, *PROMOTED[0], INTEGRATION)
    await async_promote_defaults(hass, entry)
    assert _disabled(hass, entity_id) is None
    # Disabled again later (by the integration, as a later default would):
    # the next start keeps it so.
    er.async_get(hass).async_update_entity(entity_id, disabled_by=INTEGRATION)
    added = _register(hass, entry, *PROMOTED[2], INTEGRATION)
    await async_promote_defaults(hass, entry)
    assert _disabled(hass, entity_id) is INTEGRATION
    assert _disabled(hass, added) is INTEGRATION


async def test_nothing_is_enabled_with_new_entities_switched_off(
    hass: HomeAssistant, hass_storage: dict[str, Any]
) -> None:
    entry = _entry(hass, pref_disable_new_entities=True)
    entity_id = _register(hass, entry, *PROMOTED[0], INTEGRATION)
    await async_promote_defaults(hass, entry)
    assert _disabled(hass, entity_id) is INTEGRATION
    # The round of this update is over; switching it on later changes nothing.
    assert hass_storage[STORAGE_PREFIX + entry.entry_id]["data"] == {
        "rounds": sorted(ROUNDS)
    }


@pytest.mark.parametrize(
    "stored",
    [None, [], {"rounds": "b8_controls"}, {"rounds": [1, None]}, {"other": 1}],
    ids=["no_data", "list", "text", "no_text", "other_key"],
)
async def test_an_unreadable_marker_counts_as_not_run(
    hass: HomeAssistant, hass_storage: dict[str, Any], stored: Any
) -> None:
    entry = _entry(hass)
    hass_storage[STORAGE_PREFIX + entry.entry_id] = {
        "version": 1,
        "minor_version": 1,
        "key": STORAGE_PREFIX + entry.entry_id,
        "data": stored,
    }
    entity_id = _register(hass, entry, *PROMOTED[0], INTEGRATION)
    await async_promote_defaults(hass, entry)
    assert _disabled(hass, entity_id) is None
    assert ROUND in hass_storage[STORAGE_PREFIX + entry.entry_id]["data"]["rounds"]


async def test_another_round_in_the_marker_is_kept(
    hass: HomeAssistant, hass_storage: dict[str, Any]
) -> None:
    entry = _entry(hass)
    hass_storage[STORAGE_PREFIX + entry.entry_id] = {
        "version": 1,
        "minor_version": 1,
        "key": STORAGE_PREFIX + entry.entry_id,
        "data": {"rounds": ["later_round"]},
    }
    await async_promote_defaults(hass, entry)
    assert hass_storage[STORAGE_PREFIX + entry.entry_id]["data"] == {
        "rounds": sorted(["later_round", *ROUNDS])
    }


async def test_a_failing_marker_never_stops_the_entry(
    hass: HomeAssistant, caplog: pytest.LogCaptureFixture
) -> None:
    entry = _entry(hass)
    entity_id = _register(hass, entry, *PROMOTED[0], INTEGRATION)
    with patch.object(
        default_promotion.Store, "async_save", side_effect=OSError("disk full")
    ):
        await async_promote_defaults(hass, entry)
    # Enabled; the round is tried again at the next start (harmless).
    assert _disabled(hass, entity_id) is None
    (warning,) = [item for item in caplog.records if item.levelname == "WARNING"]
    # Only the class of the error, never its text.
    assert warning.getMessage() == (
        "Entities now enabled by default could not be enabled (OSError)"
    )


async def test_the_marker_goes_with_its_entry(
    hass: HomeAssistant, hass_storage: dict[str, Any]
) -> None:
    from custom_components.bosch_buderus_heating.store_cleanup import _orphaned

    entry = _entry(hass)
    await async_promote_defaults(hass, entry)
    assert STORAGE_PREFIX + entry.entry_id in hass_storage
    await default_promotion.async_remove_promotion_marker(hass, entry.entry_id)
    assert STORAGE_PREFIX + entry.entry_id not in hass_storage
    # A file left by an entry that no longer exists is swept at the start.
    assert _orphaned(STORAGE_PREFIX + "gone", {entry.entry_id})
    assert not _orphaned(STORAGE_PREFIX + entry.entry_id, {entry.entry_id})


# --- a real start of an existing installation -----------------------------------

K40 = golden.PLANTS["k40_own_cloud"]
BOOST = "gateway-one:heatingCircuits:hc1:boostMode:control"
BOOST_DURATION = "gateway-one:heatingCircuits:hc1:boostDuration:control"
MAX_FLOW = "gateway-one:heatingCircuits:hc1:maxFlowTemp:control"


@pytest.mark.usefixtures("enable_custom_integrations")
async def test_an_update_enables_the_boost_before_it_is_added(
    hass: HomeAssistant, freezer: Any
) -> None:
    """My K40 as an installation of beta.7: the boost switch registered
    disabled by the integration, the boost duration disabled by the user,
    the maximum supply temperature disabled by the integration. A real start
    of the entry enables the boost switch before the entity is added (it is
    written during the setup, without a reload); the other two stay."""
    freezer.move_to(golden.FROZEN)
    original = golden.managed_entry
    registered: dict[str, str] = {}

    def existing(hass_: HomeAssistant, gateway: Any) -> Any:
        entry = original(hass_, gateway)
        for platform, unique_id, disabled_by in (
            ("switch", BOOST, INTEGRATION),
            ("number", BOOST_DURATION, USER),
            ("number", MAX_FLOW, INTEGRATION),
        ):
            registered[unique_id] = _register(
                hass_, entry, platform, unique_id, disabled_by
            )
        return entry

    with patch.object(golden, "managed_entry", existing):
        snapshot = await golden.build_snapshot(hass, K40)
    assert _disabled(hass, registered[BOOST]) is None
    assert _disabled(hass, registered[BOOST_DURATION]) is USER
    assert _disabled(hass, registered[MAX_FLOW]) is INTEGRATION
    assert snapshot["writes"]["switch " + BOOST]["setup"] >= 1
    assert "switch " + BOOST in snapshot["states"]
    assert "number " + BOOST_DURATION not in snapshot["states"]


# --- every fixture plant ---------------------------------------------------------

# The platforms of controls (readings change their defaults in other items).
CONTROL_PLATFORMS = frozenset({"button", "number", "select", "switch", "text", "time"})


@pytest.mark.usefixtures("enable_custom_integrations")
@pytest.mark.parametrize("name", sorted(golden.PLANTS))
async def test_the_list_matches_the_new_defaults_on_every_plant(
    hass: HomeAssistant, freezer: Any, name: str
) -> None:
    """A new installation of every plant of the golden master: each entity
    on the list is enabled by default, and every control a plant had
    disabled before (its golden file) and enabled now is on the list."""
    freezer.move_to(golden.FROZEN)
    snapshot = await golden.build_snapshot(hass, golden.PLANTS[name])
    recorded = json.loads(golden._path(name).read_text(encoding="utf-8"))
    before = {
        (row["platform"], row["unique_id"]): row["disabled_by"]
        for row in recorded["entities"]
    }
    for row in snapshot["entities"]:
        key = (row["platform"], row["unique_id"])
        if promoted(*key):
            assert row["disabled_by"] is None, key
        if (
            row["platform"] in CONTROL_PLATFORMS
            and before.get(key) == "integration"
            and row["disabled_by"] is None
        ):
            assert promoted(*key), key


# --- a legacy entry ----------------------------------------------------------------


@pytest.mark.usefixtures("enable_custom_integrations", "legacy_platform_runtime")
async def test_a_legacy_entry_enables_its_listed_controls_once(
    hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An entry of the earlier storage format (here with an air conditioner
    of the additional cloud): the switch-on timer the integration registered
    disabled is enabled before it is added; the switch-off timer the user
    disabled stays disabled."""
    from custom_components.bosch_buderus_heating.bacon.models import device_key
    from tests.test_bacon_rac_ac import ROOT, _setup

    config, account, _data, _writes, wait, registry = await _setup(
        hass, monkeypatch, enabled=False
    )
    identity = device_key(account.client.subject, "serial-A")
    on = _register(hass, config, "number", identity + ":rac_timer_on", INTEGRATION)
    off = _register(hass, config, "number", identity + ":rac_timer_off", USER)
    with (
        patch(ROOT + ".BaconAccount", return_value=account),
        patch.object(account, "run", side_effect=wait),
    ):
        assert await hass.config_entries.async_setup(config.entry_id)
        await hass.async_block_till_done()
        assert registry.async_get(on).disabled_by is None
        assert registry.async_get(off).disabled_by is USER
        # Added during the setup, without a reload of the entry.
        assert hass.states.get(on) is not None
        assert await hass.config_entries.async_unload(config.entry_id)
        await hass.async_block_till_done()
