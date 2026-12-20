"""Translate PointT enum spellings at the Home Assistant boundary."""

from __future__ import annotations

from collections.abc import Mapping

from . import hybrid_controls

_POINTT_TO_HA: dict[str, dict[str, str]] = {
    "holiday_mode": {
        value: value.lower()
        for value in (
            "SATURDAY",
            "AUTO_SAT",
            "FIX_TEMPERATURE",
            "FIX_TEMP",
            "OFF",
            "ECO",
            "LOW",
            "HIGH",
            "OFF_TD",
            "TD_OFF",
            "MIN",
            "RED",
            "NOM",
            "MAX",
            "DEM",
            "ON",
        )
    },
    "compressor_status": {"poolHeat": "pool_heat"},
    # G1: the refrigerant circuit status of the cloud in the spellings of the
    # local reading; the day of the thermal disinfection (Mo to Su, Ed: every
    # day) as on a room controller.
    "refrigerant_status": {
        "passiveDefrost": "passive_defrost",
        "testMode": "test_mode",
        "poolHeat": "pool_heat",
        "shutOff": "shutoff",
    },
    "thermal_disinfection_weekday": {
        "Mo": "monday",
        "Tu": "tuesday",
        "We": "wednesday",
        "Th": "thursday",
        "Fr": "friday",
        "Sa": "saturday",
        "Su": "sunday",
        "Ed": "daily",
    },
    # P17.2: the modes of an iCom system on an EMS1 or CAN bus.
    "legacy_bus_hc_operation_mode": {
        "permanentlyFrost": "permanently_frost",
        "permanentlyLow": "permanently_low",
        "permanentlyHigh": "permanently_high",
    },
    "legacy_bus_dhw_operation_mode": {
        "Always_Off": "always_off",
        "Always_On": "always_on",
        "Automatic": "automatic",
    },
    "hybrid_control_strategy": dict(hybrid_controls.STRATEGY_KEYS),
    # P92: the uses of a WDDW2 with a Tronic control panel (state keys are
    # lower case).
    "wddw2_operation_mode": {"handWash": "hand_wash", "dishWash": "dish_wash"},
    "data_processing_status": {
        "IN_PROGRESS": "in_progress",
        "inProgress": "in_progress",
        "COMPLETE": "completed",
        "complete": "completed",
    },
    "electric_auxiliary_heater_status": {"poolHeat": "pool_heat"},
    "energy_management_status": {
        "notConnected": "not_connected",
        "activeCh": "active_ch",
        "activeDhw": "active_dhw",
        "activeEm": "active_em",
    },
    "heating_circuit_control_type": {
        "roomflowtemp": "room_flow_temperature",
        "roompower": "room_power",
        "constants": "constant",
        "valvefbcntrl": "valve_feedback_control",
        "ISRC": "isrc",
    },
    "heating_circuit_heat_cool_mode": {"heatCool": "heat_cool"},
    "heat_source_type": {
        "No_Appliance": "no_appliance",
        "Heatpump": "heatpump",
        "OilBoiler": "boiler_oil",
        "GasBoiler": "boiler_gas",
        "unknownBoiler": "boiler_unknown",
        "Boiler": "boiler",
        "Hybrid": "hybrid",
        "gas_boiler": "boiler",
        # X99: the heat source types of a room controller; the devices write
        # "No_Applicance" so.
        "Hybrid_Gas": "hybrid_gas",
        "Hybrid_Oil": "hybrid_oil",
        "No_Applicance": "no_appliance",
    },
    # X99: the same names as the attribute heat_pump_type of the heat
    # generator sensor.
    "heat_pump_type": {
        "liquid_water": "brine_water",
        "exhaustAir_water": "exhaust_air_water",
    },
    "hot_water_operation_mode": {
        "Off": "off",
        "HCprogram": "follow_heating_program",
    },
    "isrc_support_status": {
        "notSupportedIncompatibleController": ("not_supported_incompatible_controller"),
        "notSupportedPairingEnabled": "not_supported_pairing_enabled",
        "inEvaluation": "in_evaluation",
    },
    "ventilation_operation_mode": {
        "powerVent": "power_vent",
        "fallAsleep": "fall_asleep",
    },
    "season_optimizer_mode": {
        "forcedHeat": "forced_heat",
        "forcedCool": "forced_cool",
    },
    "season_switching": {
        "forcedHeat": "forced_heat",
        "forcedCool": "forced_cool",
    },
    "pv_contact_state": {"off": "inactive", "on": "active"},
    # X125: the gateway and system update states of a running, failed and
    # finished update show as the update states running, failed, success.
    "update_status": {"run": "running", "failure": "failed", "done": "success"},
    # Home Assistant state keys are lower case.
    "hybrid_active_heat_source": {
        "additionalHeater_only": "additional_heater_only",
        "heatpump_and_additionalHeater": "heatpump_and_additional_heater",
    },
    # X99: eHybrid is a heat pump with an additional heater, not a hybrid
    # system, and has a state of its own.
    "system_type": {
        "boiler": "boiler_single",
        "eHybrid": "ehybrid",
        "hybman": "hybrid",
        "hybridBoiler": "hybrid",
    },
}


def enum_value_to_ha(translation_key: str, value: str) -> str:
    """Return a Home Assistant-safe enum option without changing PointT data."""
    return _POINTT_TO_HA.get(translation_key, {}).get(value, value)


def writable_enum_options(
    translation_key: str,
    values: tuple[str, ...],
    overrides: Mapping[str, str] | None = None,
) -> dict[str, str]:
    """Map display keys to exact wire codes, without aliases swallowing new codes.

    Reserved display keys and the escape prefix are escaped consistently even
    when only one spelling is advertised. Metadata changes cannot silently
    redirect an existing option to a different wire value. ``overrides`` (an
    RRC contract's ``option_keys``) name wire codes first; a key already
    taken falls back to the escaped code. Two codes the overrides give the
    same key are spellings of one option, such as "Off" and "off": only the
    first one is offered.
    """
    aliases = _POINTT_TO_HA.get(translation_key, {})
    canonical = {key: raw for raw, key in reversed(tuple(aliases.items()))}
    result: dict[str, str] = {}
    if overrides:
        reserved = {key for raw, key in overrides.items() if raw in values and key}
        for raw in values:
            key = overrides.get(raw)
            if key and key not in result:
                result[key] = raw
            elif key and overrides.get(result[key]) == key:
                continue
            else:
                fallback = aliases.get(raw, raw)
                if fallback in reserved or fallback in result:
                    fallback = f"pointt:{raw}"
                result[fallback] = raw
        return result
    for raw in values:
        translated = aliases.get(raw, raw)
        if canonical.get(translated) == raw:
            key = translated
        elif raw in canonical or raw in aliases or raw.startswith("pointt:"):
            key = f"pointt:{raw}"
        else:
            key = raw
        result[key] = raw
    return result
