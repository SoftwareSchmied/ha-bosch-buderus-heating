"""One-time promotion of defaults on existing installations (X67, X113, P98).

Home Assistant applies an entity's enabled default only when it registers
the entity for the first time. The controls that became enabled by default
in 0.9.3-beta.8 (X67) and the period sensors of an iCom heat pump (X113)
therefore stay disabled on an installation that registered them before. So
do the supply temperature setpoint of an iCom heating circuit, the power and
flue gas temperature of its heat source and the second hot water temperature,
unnamed disabled readings before 0.9.4 (P98, #166), and the installer access
and logging readings of an iCom gateway with its tariff optimisation, after
0.9.4, and the primary supply temperature (TC1) of a K30/K40 heat pump from
the cloud (G1).

At the first start of a config entry with a version that brings a round,
every entity of the entry whose unique ID matches the fixed list of that
round and that the integration registered disabled (``disabled_by``
integration) is enabled once. An entity the user disabled stays disabled,
and with "enable new entities" switched off for the entry nothing is
enabled. A marker per entry (a private file) records each round, so a later
start never repeats it: an entity disabled again afterwards stays disabled.

The list is fixed on purpose: it names the groups of this round and does not
follow later changes of the defaults. It runs before any entity of the entry
is added.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Mapping
from typing import Any, Final

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.storage import Store

from .const import DOMAIN
from .log_helpers import log_failure

_LOGGER = logging.getLogger(__name__)

STORAGE_VERSION: Final = 1
STORAGE_PREFIX: Final = f"{DOMAIN}.promoted_defaults."
# The round of 0.9.3-beta.8: the everyday controls (X67) and the period
# sensors of an iCom heat pump (X113).
ROUND: Final = "b8_controls"

# A gateway of the PointT cloud (no colon in its ID).
_GW: Final = r"[^:]+:"
_HC: Final = _GW + r"heatingCircuits:[^:]+:"
_DHW: Final = _GW + r"dhwCircuits:dhw[0-9]+:"
_PERIODS: Final = (
    r"(?:yesterday|previous_month|previous_year|current_month|current_year)"
)

# Platform -> unique ID patterns (``re.fullmatch``), per group of the
# decision of 2026-11-28 (FRAGEN-X67, groups 2 to 11) and X113.
PROMOTED: Final[Mapping[str, tuple[str, ...]]] = {
    "switch": (
        # 2: boost and setpoint optimization of a heating circuit.
        _HC + r"(?:boostMode|setpointOptimization):control",
        # 5: automatic absence of a ConnectKey gateway, pool heating (iCom).
        _GW + r"heatSources:(?:smartFunction:enabled|poolStatus):control",
        # 6: tariff optimisation of heating and hot water.
        _GW + r"system:variableTariff:(?:ch|dhw):optimization:control",
        # 8: WDDW2 recirculation, holiday mode of a water softener.
        _DHW + r"recirculation:enabled:control",
        _GW + r"swCircuits:[^:]+:holidayMode:enabled:control",
        # 9: room controller: fireplace, automatic absence, notification
        # light, open window detection of the system, child lock of a radio
        # device, humidity synchronisation.
        _GW + r"system:(?:fireplace|autoAway|openWindowDetection):enabled:control",
        _GW + r"gateway:notificationLight:enabled:control",
        _GW + r"devices:device[0-9]+:(?:etrv|wth|bwth|thermostat):childLock:enabled"
        r":control",
        _HC + r"cooling:humiditySync:control",
        # 10: air conditioner functions and its schedule.
        _GW + r"airConditioning:(?:fullPowerMode|sleepMode|setbackMode"
        r"|airPurificationMode|switchPrograms:enabled)",
        r"bacon:[0-9a-f]{64}:rac_feature_(?:fullPower|ionizer|sleep|setback|eco"
        r"|savePlus|breezeAway|display|childLock)Enabled",
        # 11: wallbox boost.
        _GW + r"wallbox:cp0:boost",
    ),
    "number": (
        # 2: boost duration and temperature.
        _HC + r"(?:boostDuration|boostTemperature):control",
        # 3: cooling setpoint, cooling limit, cooling level, season limits.
        _HC + r"cooling:(?:roomTempSetpoint|outdoorThreshold|temperatureLevels:on)"
        r":control",
        _GW + r"system:seasonOptimizer:(?:heatingThreshold|coolingThreshold):control",
        _HC + r"suWiCoolingThreshold:control",
        # 5: silent mode, low-noise operation, pool of the heat source.
        _GW + r"system:silentMode:(?:powerReduction|startTime|stopTime):control",
        _GW + r"system:lowNoise:duration:control",
        _GW + r"heatSources:poolSetpointTemperature:control",
        # 7: iCom on an EMS1 or CAN bus: levels, hot water levels, extra hot
        # water.
        _GW + r"heatingCircuits:hc[0-9]+:temperatureLevels:(?:day|night|normal"
        r"|exception):control",
        _DHW + r"(?:dhwSpLevels:[^:]+|extraDhw:time):control",
        # 8: WDDW2 manual setpoint, salt alarm of a water softener.
        _DHW + r"manual[sS]etpoint:control",
        _GW + r"swCircuits:[^:]+:sensor:saltLevelAlarm:control",
        # 9: room controller: open window duration and temperature, heating
        # limit of the summer/winter switching, hybrid low-noise duration.
        _GW + r"system:openWindowDetection:(?:duration|temperature):control",
        _HC + r"suWiThreshold:control",
        _GW + r"heatSources:hybrid:lowNoise:shortcut:duration",
        # 10: air conditioner and air purifier timers.
        _GW + r"airConditioning:timers:(?:on|off)",
        r"bacon:[0-9a-f]{64}:(?:rac_timer_|purifier_timer_)(?:on|off)",
        # 11: wallbox charging current.
        _GW + r"wallbox:cp0:charging_current_limit",
    ),
    "select": (
        # 3: cooling mode of a heating circuit.
        _HC + r"cooling:operationMode:control",
        # 4: active program of a hot water circuit.
        _GW + r"dhwCircuits:dhw[0-9]+:activeSwitchProgram:control",
        # 5: low-noise mode, pool mode.
        _GW + r"(?:system:lowNoise:mode|pool:additionalHeater:poolMode):control",
        # 6: hybrid control strategy.
        _GW + r"heatSources:hybrid:controlStrategy:control",
        # 7 and 8: modes of iCom on EMS1/CAN and of a WDDW2, hot water level
        # (CAN), WDDW2 boost.
        _GW + r"heatingCircuits:hc[0-9]+:operationMode:control",
        _DHW + r"(?:operationMode|activatedTemperatureLevel|charge):control",
        # 9: summer/winter switching (room controller), hybrid low noise.
        _HC + r"suWiSwitchMode:control",
        _GW + r"heatSources:hybrid:lowNoise:shortcut:control",
        # 10: air conditioner spot air direction and active schedule.
        _GW + r"airConditioning:(?:quickAirFlows|switchPrograms:activeProgram)",
        # 11: wallbox charging strategy and mode.
        _GW + r"wallbox:cp0:charging_(?:strategy|mode)",
    ),
    "button": (
        # 10: end of a temporary change of the air conditioner's schedule.
        _GW + r"airConditioning:switchPrograms:temporarySetting:enabled",
        # 11: wallbox start and pause.
        _GW + r"wallbox:cp0:(?:start|pause)_charging",
    ),
    "text": (
        # 4: names of the programs A and B.
        _GW + r"heatingCircuits:hc[0-9]+:switchPrograms:name[AB]:control",
    ),
    "sensor": (
        # X113: compressor and heater electricity and the environmental
        # energy (calculated) of an iCom heat pump, per period.
        _GW + r"recordings:heatSources:total:energyMonitoring:(?:compressor"
        r"|eheater):" + _PERIODS,
        _GW
        + r"recordings:heatSources:total:energyMonitoring:environmentalEnergy:"
        + _PERIODS
        + r":calculated",
    ),
}
# P98 (#166): the round of 0.9.4, the readings of an iCom system named and
# enabled in it: the supply temperature setpoint of a heating circuit (like
# its measured supply temperature), the power of the heat source (in total,
# heating, hot water), its flue gas temperature and the second hot water
# temperature.
P98_ROUND: Final = "p98_icom_readings"
P98_PROMOTED: Final[Mapping[str, tuple[str, ...]]] = {
    "sensor": (
        _HC + r"supplyTemperatureSetpoint",
        _GW + r"heatSources:(?:actual(?:CH|DHW)?Power|chimneyTemperature)",
        _GW + r"system:sensors:temperatures:hotWater_t2",
    ),
}
# The round after 0.9.4: the installer access and logging readings of an
# iCom gateway and its tariff optimisation (on or off, the tariff number),
# disabled or unnamed readings before.
ICOM_ACCESS_ROUND: Final = "icom_access_tariff"
ICOM_ACCESS_PROMOTED: Final[Mapping[str, tuple[str, ...]]] = {
    "sensor": (
        _GW + r"gateway:(?:instAccess|instWriteAccess|logging:userAcceptance)",
        _GW + r"application:tbso:electricity:tariffID",
    ),
    "binary_sensor": (_GW + r"application:tbso:enable",),
}
# G1 (GA095): the round of 0.9.5, the primary supply temperature (TC1) of a
# K30/K40 heat pump from the cloud, an unnamed disabled reading before and
# enabled like the same local reading now.
G1_ROUND: Final = "g1_cloud_readings"
G1_PROMOTED: Final[Mapping[str, tuple[str, ...]]] = {
    "sensor": (_GW + r"heatSources:additionalHeater:flowTemp",),
}
# Each round with its list, in the order they run.
ROUNDS: Final[Mapping[str, Mapping[str, tuple[str, ...]]]] = {
    ROUND: PROMOTED,
    P98_ROUND: P98_PROMOTED,
    ICOM_ACCESS_ROUND: ICOM_ACCESS_PROMOTED,
    G1_ROUND: G1_PROMOTED,
}
_COMPILED: Final = {
    name: {
        platform: tuple(re.compile(pattern) for pattern in patterns)
        for platform, patterns in listed.items()
    }
    for name, listed in ROUNDS.items()
}


def promoted(platform: str, unique_id: str, round_: str = ROUND) -> bool:
    """Whether an entity of this platform and unique ID is in the round."""
    return any(
        pattern.fullmatch(unique_id) for pattern in _COMPILED[round_].get(platform, ())
    )


def _store(hass: HomeAssistant, entry_id: str) -> Store[dict[str, Any]]:
    return Store(hass, STORAGE_VERSION, STORAGE_PREFIX + entry_id, private=True)


@callback
def promote(hass: HomeAssistant, entry_id: str, round_: str = ROUND) -> int:
    """Enable the listed entities of one round of one entry the integration
    registered disabled; how many."""
    registry = er.async_get(hass)
    count = 0
    for entity in er.async_entries_for_config_entry(registry, entry_id):
        if (
            entity.platform == DOMAIN
            and entity.disabled_by is er.RegistryEntryDisabler.INTEGRATION
            and promoted(entity.domain, entity.unique_id, round_)
        ):
            registry.async_update_entity(entity.entity_id, disabled_by=None)
            count += 1
    return count


async def async_promote_defaults(hass: HomeAssistant, entry: ConfigEntry[Any]) -> None:
    """Run each round once per entry; never keeps the entry from starting.

    An unreadable marker counts as not run; a marker that cannot be saved
    leaves the round to the next start (enabling again is harmless: only
    entries still disabled by the integration change)."""
    store = _store(hass, entry.entry_id)
    try:
        data = await store.async_load()
        rounds = data.get("rounds") if isinstance(data, dict) else None
        done = (
            {item for item in rounds if isinstance(item, str)}
            if isinstance(rounds, list)
            else set()
        )
        due = [name for name in ROUNDS if name not in done]
        if not due:
            return
        count = 0
        if not entry.pref_disable_new_entities:
            count = sum(promote(hass, entry.entry_id, name) for name in due)
        if count:
            _LOGGER.info("Enabled %d entities that are now enabled by default", count)
        await store.async_save({"rounds": sorted(done | set(due))})
    except Exception as err:  # optional: the entry starts in any case
        log_failure(
            _LOGGER,
            logging.WARNING,
            "Entities now enabled by default could not be enabled",
            error=err,
        )


async def async_remove_promotion_marker(hass: HomeAssistant, entry_id: str) -> None:
    """Delete the marker of a removed entry; none is fine."""
    await _store(hass, entry_id).async_remove()
