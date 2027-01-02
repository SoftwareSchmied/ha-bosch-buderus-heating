"""Dynamic read-only sensors for discovered PointT resources."""

from __future__ import annotations

import logging
import re
from collections import Counter
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from functools import lru_cache, partial
from math import fsum, isfinite
from typing import Literal, cast

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.const import (
    EVENT_HOMEASSISTANT_STOP,
    PERCENTAGE,
    REVOLUTIONS_PER_MINUTE,
    EntityCategory,
    Platform,
    UnitOfEnergy,
    UnitOfPower,
    UnitOfPressure,
    UnitOfTemperature,
    UnitOfTime,
    UnitOfVolume,
    UnitOfVolumeFlowRate,
)
from homeassistant.core import CALLBACK_TYPE, Event, HomeAssistant, callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.event import (
    async_track_time_interval,
    async_track_utc_time_change,
)
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from homeassistant.util import dt as dt_util
from homeassistant.util.unit_conversion import TemperatureConverter

from . import (
    BoschBuderusConfigEntry,
    counter_monotonic,
    exchange_counters,
    hybrid_controls,
    power_constraint_states,
    reading_placeholders,
    rrc,
    rrc_climate,
    rrc_contract_device_room,
    rrc_contract_devices,
    rrc_contract_readings,
    rrc_contract_zone,
    rrc_contracts,
    rrc_platforms,
    setpoint_off,
    switch_program_sensor,
    system_update,
    time_of_day,
)
from . import legacy_bus_controls as legacy_bus
from . import variable_tariff_prices as tariff_prices
from .aircon_program_sensor import track_aircon_program_sensors
from .aircon_pv_commissioning import track_aircon_pv_commissioning_sensors
from .bacon import purifier
from .bacon.dry_entities import track_entities as track_dry_entities
from .bacon.history import track as track_bacon_history
from .bacon.platforms import track_more as track_bacon_more
from .bacon.purifier_entities import (
    BaconPurifierSensor,
)
from .bacon.purifier_entities import (
    track_entities as track_purifier_entities,
)
from .bacon.rac_entities import track_entities as track_rac_entities
from .bacon.softener_entities import track_entities as track_softener_entities
from .brine_entity_ids import swap_brine_entity_ids
from .burner_share import (
    BURNER_PART,
    BURNER_SHARE,
    HEAT_GENERATOR_BOILER,
    boiler_electricity,
    burner_reported,
    hybrid_detected,
    hybrid_plant,
)
from .circuit_supply import canonical_supply_path, is_supply_alias
from .component_devices import track_component_devices
from .const import DOMAIN
from .control import HeldCapabilities, track_entity_once, unchanged_input
from .coordinator import BoschBuderusDataUpdateCoordinator, Freshness, ResourceSnapshot
from .derived import (
    DEW_POINT_HUMIDITY_LEAF,
    DEW_POINT_KEY,
    DEW_POINT_TEMPERATURE,
    MAGNUS_A,
    MAGNUS_B_CELSIUS,
    DewPointCalculation,
    calculate_dew_point,
)
from .derived_sensors import track_calculated_sensors
from .device import device_info_for_resource, grouped_entity_name
from .dhw_heat_pump_state import track_dhw_state_sensor
from .dhw_instant import is_instant_zero
from .dhw_safety import is_dhw_safety_path
from .discovery_partial import PLANT_MODEL, names_waiting, waits_for_names
from .energy_contracts import (
    assess_energy,
    compressor_is_electricity,
    is_energy_collection,
    reports_electricity_parts,
)
from .entity_keys import LEGACY_KEYS as _LEGACY_KEYS
from .enum_translation import enum_value_to_ha
from .environmental_energy import (
    ENABLED_BY_DEFAULT as ENVIRONMENTAL_ENABLED_BY_DEFAULT,
)
from .environmental_energy import environmental_energy, has_environmental_energy
from .estimated_energy import track_estimated_energy_sensors
from .exchange_counters import (
    COUNTER_STATE_CLASSES,
    ExchangeCounterGuard,
    async_counter_guard,
)
from .faults import (
    MAX_FAULT_ATTRIBUTES,
    ActiveFault,
    fault_code_search_url,
    fault_severity_label,
    fault_summary,
    no_active_faults_label,
)
from .gateway_admin import (
    SIGNAL_UNITS,
    WIFI_SIGNAL_PATH,
    WIZARD_STEPS_PATH,
    wizard_steps_text,
)
from .gateway_clock import track_clock_deviation_sensor
from .gateway_part_number import track_part_number_sensor
from .given_entity_ids import move_given_entity_ids, reading_name
from .heat_generator_sensor import track_heat_generator_sensor
from .heat_source_list_sensor import track_heat_source_list_sensors
from .held_readings import held_snapshot
from .holidays import (
    HolidayPeriod,
    HolidayState,
    holiday_timezone,
    is_holiday_period_path,
    is_holiday_resource_path,
    parse_holiday_state,
)
from .humidity_reading import is_humidity_path, is_placeholder, plausible_humidity
from .i18n import localize
from .icom_country import track_icom_country_sensor
from .icom_profile import is_icom_gateway
from .local_gap_fill import lost_gap_source
from .local_load_sensors import track_local_load_sensors
from .local_only import (
    MAX_STATES,
    LocalOnlyDefinition,
    below_range_attributes,
    diagnostic,
    flag_state,
    shown_text,
    state_key,
)
from .local_only_sensor import (
    FLOW_TRANSLATION_KEY,
    clean_registered_local_only,
    hand_over_open,
    hand_over_while_running,
    keeps_local_entity,
    track_local_only_sensors,
)
from .observations import Observation
from .operation_setpoints import is_operation_setpoints, setpoints
from .outdoor_unit_software import track_outdoor_unit_software_sensor
from .performance import COLLECTIONS as _GATEWAY_COLLECTIONS
from .performance import (
    HEAT_PUMP_COUNTERS,
    heat_pump_counters_offered,
    heat_pump_environmental,
)
from .performance_sensors import track_performance_sensors
from .plant_inputs import plant_result_open, track_plant
from .platform_scope import DiscoveryLifecycle, PlatformScope, setup_platform
from .pointt import Resource
from .pointt.metrics import RequestMetrics
from .pointt.models import JsonValue
from .pointt.redaction import resource_path_template
from .program_names import coded_display_name, is_circuit_name_path, value_config
from .read_contracts import assess_runtime, is_monitor_collection, is_runtime_path
from .recordings.sensor import track_recording_sensors
from .resource_catalog import (
    APPLIANCE_FLAG_PATTERN,
    ENERGY_MONITORING_DIRECTORY,
    FAN_SPEED_SETPOINT_PATH,
    UNKNOWN_ENUM,
    UNKNOWN_NUMBER,
    UNKNOWN_TEXT,
    CapabilityMaturity,
    PollGroup,
    additional_app_value,
    capability_maturity,
    cloud_named_reading,
    configured_device_name,
    entity_enabled_by_default,
    icom_local_reading,
    is_additional_app_scalar,
    is_opt_in_diagnostic_resource,
    is_read_only_control_mirror,
    path_below_group,
    plant_duplicate_paths,
    plant_repeated_collections,
    poll_group,
    qualified_text_name,
    resource_name,
    supports_entity,
    unknown_entity_kind,
)
from .rrc_device_entities import RadioSignalSensor, track_radio_devices
from .rrc_platforms import generic_presentation
from .start_counters import (
    OPTIONAL_START_COUNTER_KEY,
    START_COUNTER_KEYS,
    assess_start_counter,
    is_start_counter_path,
    start_counter_placeholder,
)
from .startup_data import startup_placeholder
from .state_twins import StateTwinName
from .switch_programs import (
    assess_switch_program,
    is_switch_program_path,
)
from .unit_contracts import (
    DURATION_UNITS,
    ENERGY_UNITS,
    POWER_UNITS,
    PRESSURE_UNITS,
    TEMPERATURE_UNITS,
    canonical_unit,
    implied_unit,
)
from .update_gate import follow_clock, untouched
from .variable_tariff import TARIFF_ENABLE_PATH
from .variable_tariff_entities import track_tariff_sensor
from .wallbox_entities import track_wallbox_entities
from .wallbox_history_sensor import track_wallbox_history_sensors
from .wallbox_sensor import DESCRIPTIONS as WALLBOX_DESCRIPTIONS
from .wallbox_sensor import WallboxSensor
from .water_softener import PHASES, softener_capability, softener_unit, softener_value
from .water_softener_capacity import (
    track_capacity_sensor as track_softener_capacity,
)
from .water_softener_history import track_softener_history_sensors
from .write_policies import context_of, rrc_kwargs
from .zone_inclusion import track_zone_inclusion
from .zone_radio_devices import (
    ZoneRadioConnectionLostSensor,
    ZoneRadioSignalSensor,
    is_zone_radio_connection_lost,
    track_zone_radio_devices,
)

type ValueKind = Literal[
    "value",
    "unknown_number",
    "unknown_enum",
    "unknown_flag",
    "unknown_text",
    "time_of_day",
    "nested",
    "values",
    "enum_values",
    "heat_demand",
    "total_electricity",
    "environmental_energy",
    "system_info",
    "pressure_status",
    "dew_point",
    "switch_program",
    "local_state",
    "update_report",
    # F-07, L-44: the variable tariff of a K30/K40 (``variable_tariff_prices``).
    "price_info",
    "price_level",
    # L-46: the completed setup steps of a gateway (``gateway_admin``).
    "wizard_steps",
]

_LOGGER = logging.getLogger(__name__)
_MAX_TRACKED_UNKNOWN_ENUM_VALUES = 16
# G3 (GA095 question 7): kelvin per second, as a radiator valve reports it.
TEMPERATURE_GRADIENT_UNIT = "K/s"
_METRIC_WRITE_INTERVAL = timedelta(seconds=60)

_REQUEST_METRIC_DESCRIPTIONS = (
    SensorEntityDescription(
        key="pointt_api_requests_total",
        translation_key="pointt_api_requests_total",
        native_unit_of_measurement="requests",
        # O104: counts from the start of the integration (``last_reset``).
        state_class=SensorStateClass.TOTAL,
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
    ),
    SensorEntityDescription(
        key="pointt_api_requests_last_hour",
        translation_key="pointt_api_requests_last_hour",
        native_unit_of_measurement="requests",
        state_class=SensorStateClass.MEASUREMENT,
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
    ),
    SensorEntityDescription(
        key="pointt_api_response_time_last_hour",
        translation_key="pointt_api_response_time_last_hour",
        native_unit_of_measurement=UnitOfTime.MILLISECONDS,
        device_class=SensorDeviceClass.DURATION,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=1,
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
    ),
)

_SYSTEM_PRESSURE_PATH = "/heatSources/systemPressure"
_SYSTEM_PRESSURE_RANGE_PATH = "/heatSources/systemPressureRange"
# A4: volume flows (pump, brine circuit, hot water) carry the translations of
# their measuring range attribute.
_VOLUME_FLOW = re.compile(r"volumeflow$", re.IGNORECASE)
_CAMEL_BOUNDARY = re.compile(r"(?<=[a-z0-9])(?=[A-Z])")
# O107: the enums whose device spellings are matched to their options.
_NORMALIZED_ENUM_KEYS = frozenset(
    {"isrc_installation_status", "isrc_support_status", "season_optimizer_mode"}
)
_PRESSURE_STATUS_OPTIONS = (
    "critical_low",
    "low",
    "normal",
    "high",
    "critical_high",
)

# PointT uses percent for several unrelated measurements. Match only resources
# whose semantics are known, so modulation, signal quality, and power reduction
# do not accidentally receive a misleading Home Assistant device class.
_PERCENTAGE_DEVICE_CLASS_PATTERNS = (
    (
        re.compile(
            r"^(?:/heatingCircuits/[^/]+/actualHumidity|/zones/zone[^/]+/averageActualHumidity|/devices/(?!list$)[^/]+/actualHumidity|/ventilation/zone[^/]+/(?:maxRelativeHumidity|sensors/internalHumidity))$"
        ),
        SensorDeviceClass.HUMIDITY,
    ),
    (
        re.compile(r"^/devices/(?!list$)[^/]+/battery$"),
        SensorDeviceClass.BATTERY,
    ),
)

_HEAT_DEMAND_OPTIONS = (
    "none",
    "ch",
    "dhw",
    "frost",
    "ch_dhw",
    "ch_frost",
    "dhw_frost",
    "ch_dhw_frost",
)

_KNOWN_MULTIPART_KEYS = ("total", "ch", "cooling", "dhw")
_SYSTEM_PRESSURE_RANGE_KEYS = (
    "highSystemPressure",
    "absoluteHighPressure",
    "lowSystemPressure",
    "shutOfPressureThreshold",
    "highPressureThreshold",
    "lowPressureThreshold",
)

_SYSTEM_INFO_FIELDS: dict[str, str] = {
    "ProductName": "produktname",
    "SwUpdateType": "software_update_typ",
    "SwIdenStr": "software_kennung",
    "SwIdenStr2": "software_kennung_2",
    "SwIdenStr3": "software_kennung_3",
    "SwIdenStr4": "software_kennung_4",
    "ModuleSerialNumber": "modul_seriennummer",
    "No": "nummer",
    "ModuleHwIdentStr": "modul_hardware_kennung",
    "HwVersion": "hardwareversion",
    "ProductSerialNumber": "produkt_seriennummer",
    "Ver": "version",
    "Ver2": "version_2",
    "Ver3": "version_3",
    "Ver4": "version_4",
    "Id": "id",
    "ProductTtn": "produkt_typnummer",
    "ModuleTtn": "modul_typnummer",
    "SwStatus": "softwarestatus",
    "ProductUuid": "produkt_uuid",
}

_SYSTEM_INFO_LABEL_FIELDS = (
    "ProductName",
    "ModuleHwIdentStr",
    "ProductTtn",
    "ModuleTtn",
    "Id",
)
_SYSTEM_INFO_VERSION_FIELDS = ("Ver", "HwVersion", "SwIdenStr")
_MAX_SENSOR_STATE_LENGTH = 255

# P10.4: the summer state an iCom gateway reports for a circuit's season.
_SUMMER_WINTER_MODE = "heating_circuit_summer_winter_mode"
IDLE_SUMMER_STATE = "idle"
_ENUM_OPTIONS: dict[str, tuple[str, ...]] = {
    "rrc_user_mode": ("manual", "clock"),
    "heat_demand": _HEAT_DEMAND_OPTIONS,
    "compressor_status": (
        "off",
        "heating",
        "cooling",
        "dhw",
        "pool",
        "pool_heat",
        "defrost",
        "alarm",
    ),
    "electric_auxiliary_heater_status": (
        "off",
        "heating",
        "dhw",
        "pool",
        "pool_heat",
        "defrost",
        "alarm",
    ),
    "auxiliary_heater_operation_mode": ("off", "manual", "auto"),
    # G1: the states of the same local reading (``local_only``).
    "refrigerant_status": (
        "idle",
        "startup",
        "heating",
        "cooling",
        "defrost",
        "passive_defrost",
        "shutoff",
        "alarm",
        "test_mode",
        "off",
        "dhw",
        "pool",
        "pool_heat",
    ),
    # G1: the day of the thermal disinfection, as on a room controller.
    "thermal_disinfection_weekday": (
        "monday",
        "tuesday",
        "wednesday",
        "thursday",
        "friday",
        "saturday",
        "sunday",
        "daily",
    ),
    "pv_contact_state": ("inactive", "active"),
    "data_processing_status": ("in_progress", "completed"),
    "hybrid_control_strategy": tuple(
        dict.fromkeys(hybrid_controls.STRATEGY_KEYS.values())
    ),
    "season_optimizer_mode": (
        "off",
        "heating",
        "cooling",
        "automatic",
        "forced_heat",
        "forced_cool",
    ),
    "isrc_support_status": (
        "not_supported_incompatible_controller",
        "not_supported_pairing_enabled",
        "supported",
        "in_evaluation",
    ),
    # O107: seen on a real plant; further advertised values are added.
    "isrc_installation_status": ("timeout",),
    "heating_circuit_switch_program_mode": ("level", "levels", "absolute"),
    "heating_circuit_operation_mode": ("off", "manual", "auto"),
    "heating_circuit_overall_status": (
        "ch_enabled",
        "ch_disabled",
        "emergency_mode",
        "floor_drying",
        "summer_idle",
        "boost",
        "away",
        "holiday",
        "cooling_manual_on",
        "cooling_manual_off",
        "heating_manual_on",
        "heating_manual_off",
        "heating_auto",
    ),
    "heating_circuit_summer_winter_mode": ("off", "forced", "cooling"),
    "heating_circuit_summer_winter_switch_mode": (
        "off",
        "automatic",
        "forced",
        "cooling",
    ),
    "heating_circuit_heat_cool_mode": ("heat", "cool", "heat_cool"),
    "heating_circuit_type": ("floor", "radiator", "convector"),
    "heating_circuit_control_type": (
        "room",
        "outdoor",
        "wdc",
        "wdcoptimized",
        "wdcsimplified",
        "mpc",
        "room_flow_temperature",
        "room_power",
        "constant",
        "valve_feedback_control",
        "isrc",
        "vbh",
        "external",
    ),
    "heating_circuit_cooling_control_type": (
        "constant",
        "rtcc_with_dewpoint",
        "rtcc_no_dewpoint",
    ),
    "hot_water_temperature_level": ("off", "low", "high", "eco"),
    "hot_water_operation_mode": (
        "off",
        "low",
        "high",
        "ownprogram",
        "eco",
        "follow_heating_program",
    ),
    "hot_water_overall_status": (
        "dhw_enabled",
        "dhw_disabled",
        "auto",
        "manual_off",
        "manual_on_low",
        "manual_on_eco",
        "manual_on_high",
        "extra",
        "away",
        "holiday",
        "floor_drying",
        "td",
    ),
    "on_off_state": ("off", "on", "stop", "start"),
    "heat_pump_type": ("air_water", "brine_water", "exhaust_air_water", "water_water"),
    "heat_source_type": (
        "no_appliance",
        "heatpump",
        "boiler",
        "boiler_oil",
        "boiler_gas",
        "boiler_unknown",
        "hybrid",
        "hybrid_gas",
        "hybrid_oil",
    ),
    "system_type": (
        "heatpump_single",
        "heatpump_cascade",
        "boiler_single",
        "hybrid",
        "ehybrid",
    ),
    "energy_management_status": (
        "not_connected",
        "inactive",
        "active_ch",
        "active_dhw",
        "active_em",
        "connected",
        "active",
        "error",
    ),
    "outdoor_temperature_source": ("appliance", "internet", "roomcontroller"),
    # L-45: the four values of the gateways; supported and active of earlier
    # releases stay known.
    "support_status": (
        "not_supported",
        "supported",
        "active",
        "vta_gateway",
        "blocked",
        "in_evaluation",
    ),
    "update_status": ("idle", "running", "success", "failed"),
    "pressure_status": _PRESSURE_STATUS_OPTIONS,
    "hybrid_active_heat_source": (
        "heatpump_only",
        "appliance_only",
        "both",
        "none",
        "unknown",
        "additional_heater_only",
        "heatpump_and_additional_heater",
    ),
    # The fan level of a ventilation zone read through the cloud, with the
    # states of the local fan level.
    "ventilation_fan_level": ("off", "min", "red", "nom", "max", "dem"),
    "low_noise_mode": ("inactive", "active_off", "active_low"),
}


@dataclass(frozen=True, slots=True)
class _PressureLimits:
    """Validated PointT pressure thresholds in bar."""

    technical_minimum: float
    shutdown_pressure: float
    normal_minimum: float
    # S-03: None when the gateway reports only the three lower limits.
    normal_maximum: float | None = None
    upper_pressure_limit: float | None = None
    absolute_maximum: float | None = None

    def as_attributes(self) -> dict[str, str | float]:
        """Return stable numeric attributes for Home Assistant automations."""
        attributes = {
            "technical_minimum_bar": self.technical_minimum,
            "shutdown_pressure_bar": self.shutdown_pressure,
            "normal_minimum_bar": self.normal_minimum,
            "normal_maximum_bar": self.normal_maximum,
            "upper_pressure_limit_bar": self.upper_pressure_limit,
            "absolute_maximum_bar": self.absolute_maximum,
        }
        return {key: value for key, value in attributes.items() if value is not None}


@dataclass(frozen=True, kw_only=True)
class BoschBuderusSensorEntityDescription(SensorEntityDescription):
    """Describe one scalar state extracted from a PointT resource."""

    resource_path: str
    value_kind: ValueKind = "value"
    value_key: str | None = None
    value_scale: float = 1.0
    unique_key: str
    secondary_resource_path: str | None = None
    # FX2 (m3): a free text named with the parts of its path below its group,
    # as another reading of its group has its own name.
    qualified_name: bool = False


def legacy_unique_keys() -> tuple[tuple[str, str], ...]:
    """P94: the path of each reading whose sensor keeps a legacy unique ID
    (``<gateway>:gateway:<key>``), with the key; for the diagnostics."""
    return tuple((path, key) for (path, _value_key), key in _LEGACY_KEYS.items())


# The produced heat of an energy collection.
PRODUCED_PART = "outputProduced"

_UNSAFE_SUBKEY_TOKENS = (
    "inclusiontime",
    "ip",
    "mac",
    "serial",
    "ssid",
    "uuid",
    "recipeid",
    "updateid",
)


# Read-only platform fed by coordinators: no limit on parallel updates.
PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant,
    entry: BoschBuderusConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    setup_platform(entry, Platform.SENSOR, async_add_entities, _setup_entities)


def _setup_entities(
    entry: PlatformScope,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Create entities from every safe resource found during discovery."""
    from . import enable_promoted_defaults, remove_never_entities

    # 8C-c (P49b): hand over or remove local-only entries before any entity
    # is added; Home Assistant may register added entities at once.
    for coordinator in entry.coordinators:
        clean_registered_local_only(coordinator)
        # Managed entries: the entry setup's cleanup of entries that can
        # never be entities, per cloud view (legacy entries run it there).
        remove_never_entities(coordinator)
        # LOE-1: entries disabled by an earlier default, now enabled by
        # default (the user's choice stays); before the entities are added.
        enable_promoted_defaults(coordinator)
        # Before the entities are added: no entity changes its ID while shown.
        # I201: the brine temperatures first (their names were swapped).
        swap_brine_entity_ids(coordinator)
        move_given_entity_ids(coordinator)
    if (account := entry.bacon) is not None:
        track_dry_entities(entry, account, async_add_entities, "sensor")
        track_rac_entities(entry, account, async_add_entities, "sensor")
        track_purifier_entities(
            entry,
            account,
            async_add_entities,
            BaconPurifierSensor,
            purifier.SENSORS,
            sensor=True,
        )
        track_softener_entities(entry, account, async_add_entities, "sensor")
        track_bacon_more(entry, account, async_add_entities, "sensor")
        # P18.3: daily and monthly electricity use as statistics, no entities.
        track_bacon_history(entry, account)
    track_wallbox_entities(Platform.SENSOR, entry, async_add_entities)
    track_wallbox_history_sensors(entry, async_add_entities)
    track_aircon_program_sensors(entry, async_add_entities)
    track_aircon_pv_commissioning_sensors(entry, async_add_entities)  # R-25
    entities: list[SensorEntity] = []
    entities.extend(
        WallboxSensor(coordinator, description)
        for coordinator in entry.wallboxes
        for description in WALLBOX_DESCRIPTIONS
    )
    if entry.metrics is not None:
        entities.extend(
            BoschBuderusRequestMetricSensor(
                entry.entry_id,
                entry.metrics,
                description,
                current=entry.current,
            )
            for description in _REQUEST_METRIC_DESCRIPTIONS
        )
    for coordinator in entry.coordinators:
        entities.extend(
            (
                BoschBuderusActiveFaultsSensor(coordinator),
                BoschBuderusActiveNotificationsSensor(coordinator),
            )
        )
        track_entity_once(
            entry,
            coordinator,
            async_add_entities,
            partial(_has_holiday_periods, coordinator),
            partial(BoschBuderusNextHolidaySensor, coordinator),
        )
        _track_resource_sensors(entry, coordinator, async_add_entities)
        _track_source_sensors(entry, coordinator, async_add_entities)
        track_estimated_energy_sensors(entry, coordinator, async_add_entities)
        track_calculated_sensors(entry, coordinator, async_add_entities)
        track_local_only_sensors(entry, coordinator, async_add_entities)
        track_recording_sensors(entry, coordinator, async_add_entities)
        track_softener_history_sensors(entry, coordinator, async_add_entities)
        track_softener_capacity(entry, coordinator, async_add_entities)  # L-39
        track_performance_sensors(entry, coordinator, async_add_entities)
        # The plant model (no entity of its own): its stored row is read
        # before its first result.
        track_plant(entry, coordinator)
        # Optional devices per component (off by default; no entities).
        track_component_devices(entry, coordinator)
        track_heat_generator_sensor(entry, coordinator, async_add_entities)
        track_outdoor_unit_software_sensor(entry, coordinator, async_add_entities)
        track_tariff_sensor(entry, coordinator, async_add_entities)
        track_heat_source_list_sensors(entry, coordinator, async_add_entities)
        track_clock_deviation_sensor(entry, coordinator, async_add_entities)
        # L-25: the country of an iCom heat pump (private, disabled).
        track_icom_country_sensor(entry, coordinator, async_add_entities)
        # L-06: the hot water state of a heat pump system (calculated).
        track_dhw_state_sensor(entry, coordinator, async_add_entities)
        track_local_load_sensors(entry, coordinator, async_add_entities)
        track_radio_devices(entry, coordinator, async_add_entities, RadioSignalSensor)
        track_zone_radio_devices(
            entry, coordinator, async_add_entities, ZoneRadioSignalSensor
        )
        track_zone_radio_devices(
            entry, coordinator, async_add_entities, ZoneRadioConnectionLostSensor
        )
        # L-27: the radio room devices per circuit (disabled diagnostics).
        track_zone_inclusion(entry, coordinator, async_add_entities)
        # B-08: the part number of the gateway (disabled, read once).
        track_part_number_sensor(entry, coordinator, async_add_entities)
        rrc_platforms.track(Platform.SENSOR, entry, coordinator, async_add_entities)
    async_add_entities(entities)


def _track_source_sensors(
    entry: DiscoveryLifecycle,
    coordinator: BoschBuderusDataUpdateCoordinator,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add the optional per-source entities once a local access exists."""
    seen: set[str] = set()
    checked: list[frozenset[str]] = []

    @callback
    def discover() -> None:
        selection = coordinator.local_selection
        if selection is None or not selection.has_local_access:
            return
        paths = frozenset(coordinator.resources)
        if checked and checked[-1] == paths:
            return  # nothing new since the last check
        checked[:] = [paths]
        additions = []
        for description in build_sensor_descriptions(
            coordinator.resources,
            **rrc_kwargs(context_of(coordinator).rrc_plant),
            icom=is_icom_gateway(coordinator.gateway),
        ):
            if not source_entity_eligible(description):
                continue
            for source in SOURCES:
                key = f"{description.unique_key}:{source}"
                if key not in seen:
                    seen.add(key)
                    additions.append(
                        BoschBuderusSourceSensor(coordinator, description, source)
                    )
        if additions:
            async_add_entities(additions)

    discover()
    entry.async_on_unload(coordinator.async_add_listener(discover))


def _has_holiday_periods(coordinator: BoschBuderusDataUpdateCoordinator) -> bool:
    return any(is_holiday_period_path(path) for path in coordinator.resources)


def _local_gaps(coordinator: object) -> Mapping[str, ResourceSnapshot]:
    """0f no. 26: the readings only the local access has (``local_gap_fill``),
    for a view that serves them; none for any other coordinator."""
    gaps = getattr(coordinator, "local_gaps", None)
    return gaps() if callable(gaps) else {}


def _track_resource_sensors(
    entry: DiscoveryLifecycle,
    coordinator: BoschBuderusDataUpdateCoordinator,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Keep registered metadata sensors and add recovered values exactly once."""
    resources = dict(coordinator.resources)
    for path in coordinator.startup_data.registered_paths():
        if path not in resources:
            resources[path] = startup_placeholder(path)
    # 0f no. 26: a reading only the local access has gets its entity with the
    # first build of a view, not one update later (no gap at a new start).
    for path, gap in _local_gaps(coordinator).items():
        resources.setdefault(path, gap.resource)
    rrc_plant = context_of(coordinator).rrc_plant
    icom = is_icom_gateway(coordinator.gateway)
    descriptions_by_key = {
        item.unique_key: item
        for item in build_sensor_descriptions(
            resources, **rrc_kwargs(rrc_plant), icom=icom
        )
    }
    for path in coordinator.registered_start_counter_paths:
        # Keep both registered identities after a schema change. The scalar
        # and multipart total must never share a statistic or replace each other.
        for scalar in coordinator.registered_start_counter_shapes[path]:
            placeholder = start_counter_placeholder(path, scalar=scalar)
            for item in build_sensor_descriptions(
                {path: placeholder}, **rrc_kwargs(rrc_plant)
            ):
                descriptions_by_key.setdefault(item.unique_key, item)
    descriptions = tuple(descriptions_by_key.values())
    seen = {description.unique_key for description in descriptions}
    checked: list[Mapping[str, Resource]] = []
    # O83: paths whose failed hand-over was already reported as a warning.
    warned: set[str] = set()
    # DEV-NAME: the names the plant model's result decides (X112: the heat
    # of a hybrid system's gateway is the boiler's) wait for it; an entity
    # registered before keeps its own.
    waiting: set[str] = set()
    held: list[BoschBuderusSensor] = []

    def waits(entity: BoschBuderusSensor) -> bool:
        return waits_for_names(
            entity.entity_description.resource_path, waiting
        ) and not _registered_sensor(coordinator, entity)

    def release() -> None:
        waiting.clear()
        later = [
            BoschBuderusSensor(coordinator, entity.entity_description)
            for entity in held
        ]
        held.clear()
        if later:
            async_add_entities(later)
        checked.clear()
        recover()

    if plant_result_open(entry, coordinator, release):
        waiting.update(names_waiting((PLANT_MODEL,)))
    # A reviewed local-only entity of the same reading stays its entity; the
    # cloud reading becomes its second source (``local_only_pair``).
    first = [
        BoschBuderusSensor(coordinator, item)
        for item in descriptions
        if not keeps_local_entity(coordinator, item.resource_path)
    ]
    held.extend(entity for entity in first if waits(entity))
    async_add_entities([entity for entity in first if entity not in held])

    @callback
    def recover() -> None:
        recovered = {
            path: snapshot.resource
            for path, snapshot in (coordinator.data or {}).items()
            if snapshot.available
        }
        # P69: a reading the cloud refuses, read by a local iCom access,
        # becomes the entity the cloud's reading would have (same ID).
        recovered.update(coordinator.icom_supplement_resources())
        if unchanged_input(checked, recovered):
            return
        entities = []
        for description in build_sensor_descriptions(
            recovered,
            **rrc_kwargs(context_of(coordinator).rrc_plant),
            icom=icom,
            context=coordinator.resources,
        ):
            if description.unique_key in seen:
                continue
            if keeps_local_entity(coordinator, description.resource_path):
                seen.add(description.unique_key)
                continue  # the reviewed local-only entity stays
            entity = BoschBuderusSensor(coordinator, description)
            if waits(entity):
                continue  # added once the plant model has its result
            seen.add(description.unique_key)
            entities.append(entity)
        if not entities:
            return
        # 8C-c while running: a local-only entry of the same reading is
        # handed over first, so this sensor continues its entity ID.
        handing = hand_over_while_running(
            coordinator, {item.entity_description.resource_path for item in entities}
        )
        if handing is None:
            async_add_entities(entities)
            return
        paths, done = handing
        if now := [
            item
            for item in entities
            if item.entity_description.resource_path not in paths
        ]:
            async_add_entities(now)
        later = [
            item for item in entities if item.entity_description.resource_path in paths
        ]

        async def add_after_hand_over() -> None:
            errors = sorted(
                {
                    type(item).__name__
                    for item in await done
                    if isinstance(item, Exception)
                }
            )
            # A failed, skipped or still pending hand-over: never a second
            # entity ID now; the next update tries again.
            retry = [
                item
                for item in later
                if hand_over_open(coordinator, item.entity_description.resource_path)
            ]
            if errors:
                _log_hand_over_failure(
                    warned,
                    {item.entity_description.resource_path for item in retry or later},
                    errors,
                )
            for item in retry:
                seen.discard(item.entity_description.unique_key)
            if retry:
                checked.clear()  # the next update builds them again
                _LOGGER.debug(
                    "%d cloud sensors wait for their local-only entities and are "
                    "added with a later update",
                    len(retry),
                )
            if ready := [item for item in later if item not in retry]:
                if recovered_paths := sorted(
                    path
                    for item in ready
                    if (path := item.entity_description.resource_path) in warned
                ):
                    warned.difference_update(recovered_paths)
                    _LOGGER.info(
                        "Handing local-only entities over to cloud sensors "
                        "succeeded on a later try: %s",
                        ", ".join(resource_path_template(p) for p in recovered_paths),
                    )
                async_add_entities(ready)

        if (owner := coordinator.config_entry) is not None:
            # Cancelled with the entry: nothing is added after an unload.
            owner.async_create_background_task(
                coordinator.hass,
                add_after_hand_over(),
                "home_comfort_sensor_after_hand_over",
            )

    entry.async_on_unload(coordinator.async_add_listener(recover))


def _registered_sensor(
    coordinator: BoschBuderusDataUpdateCoordinator, entity: SensorEntity
) -> bool:
    """The entity is registered from an earlier start (its ID stays)."""
    unique_id = entity.unique_id
    return (
        unique_id is not None
        and er.async_get(coordinator.hass).async_get_entity_id(
            Platform.SENSOR, DOMAIN, unique_id
        )
        is not None
    )


def _log_hand_over_failure(
    warned: set[str], paths: set[str], errors: list[str]
) -> None:
    """O83: a warning once per path with the error type, then debug only."""
    new = sorted(path for path in paths if path not in warned)
    warned.update(new)
    if new:
        _LOGGER.warning(
            "Handing local-only entities over to cloud sensors failed (%s) for "
            "%s; it is tried again with a later update",
            ", ".join(errors),
            ", ".join(resource_path_template(path) for path in new),
        )
    if repeated := sorted(paths.difference(new)):
        _LOGGER.debug(
            "Handing local-only entities over to cloud sensors failed again (%s) "
            "for %s",
            ", ".join(errors),
            ", ".join(resource_path_template(path) for path in repeated),
        )


class BoschBuderusRequestMetricSensor(SensorEntity):
    """Expose account-wide PointT request metrics without causing API calls.

    G2: one trigger, a minute timer, writes the state only when a shown value
    changed; the observation time alone is no change. The last state is
    written when Home Assistant stops or the entity is removed.
    """

    _attr_has_entity_name = True
    _attr_should_poll = False
    # Per-category counters and the observation time change with nearly every
    # request: shown as attributes, but not recorded.
    _unrecorded_attributes = frozenset(
        {
            "observation_seconds",
            "requests_by_category",
            "requests_by_method",
            "responses_by_status_class",
            "outcomes",
            "requests_by_type",
            "responses_by_http_status",
        }
    )

    def __init__(
        self,
        entry_id: str,
        metrics: RequestMetrics,
        description: SensorEntityDescription,
        *,
        current: Callable[[], bool] = lambda: True,
    ) -> None:
        self.entity_description = description
        self._metrics = metrics
        self._current = current
        self._attr_unique_id = f"{entry_id}:request_metrics:{description.key}"
        if description.state_class is SensorStateClass.TOTAL:
            # The count starts anew with each start of the integration.
            self._attr_last_reset = metrics.started_utc
        # Worked out once per state write; None before the first one.
        self._summary: dict[str, object] | None = None
        self._written: tuple[object, ...] | None = None
        self._stop_unsub: CALLBACK_TYPE | None = None

    async def async_added_to_hass(self) -> None:
        """Check for changed values once a minute; no other listener.

        Removal writes nothing: the counts start anew with the next start, and
        stopping Home Assistant records the last ones.
        """
        await super().async_added_to_hass()
        # Home Assistant writes this first state right after this method.
        self._summary = self._metrics.entity_summary()
        self._written = self._shown()
        self.async_on_remove(
            async_track_time_interval(
                self.hass, self._minute_reached, _METRIC_WRITE_INTERVAL
            )
        )
        self._stop_unsub = self.hass.bus.async_listen_once(
            EVENT_HOMEASSISTANT_STOP, self._stopping
        )
        self.async_on_remove(self._cancel_stop)

    @callback
    def _minute_reached(self, _now: datetime) -> None:
        if self._changed():
            self.async_write_ha_state()

    @callback
    def _stopping(self, _event: Event) -> None:
        self._stop_unsub = None
        if self._changed():
            self.async_write_ha_state()

    @callback
    def _cancel_stop(self) -> None:
        if self._stop_unsub is not None:
            self._stop_unsub()
            self._stop_unsub = None

    def _changed(self) -> bool:
        """Refresh the summary; whether the shown state differs from the last."""
        self._summary = self._metrics.entity_summary()
        shown = self._shown()
        if shown == self._written:
            return False
        self._written = shown
        return True

    def _shown(self) -> tuple[object, ...]:
        if not self.available:
            return (False,)
        attributes = dict(self.extra_state_attributes)
        attributes.pop("observation_seconds", None)
        return (True, self.native_value, attributes)

    def _current_summary(self) -> dict[str, object]:
        if self._summary is None:
            return self._metrics.entity_summary()
        return self._summary

    @property
    def available(self) -> bool:
        return self._current()

    @property
    def native_value(self) -> int | float | None:
        summary = self._current_summary()
        if self.entity_description.key == "pointt_api_requests_total":
            return cast(int, summary["requests_total"])
        rolling = cast(dict[str, object], summary["rolling_60_minutes"])
        if self.entity_description.key == "pointt_api_requests_last_hour":
            return cast(int, rolling["requests_total"])
        return cast(float | None, rolling["average_successful_response_time_ms"])

    @property
    def extra_state_attributes(self) -> dict[str, object]:
        summary = self._current_summary()
        if self.entity_description.key == "pointt_api_requests_total":
            total_keys = (
                "observation_seconds",
                "requests_successful",
                "requests_failed",
                "success_rate_percent",
                "retry_attempts",
                "fallback_requests",
                "rate_limit_events",
                "requests_by_category",
                "requests_by_method",
                "responses_by_status_class",
                "outcomes",
            )
            return {key: summary[key] for key in total_keys}
        rolling = cast(dict[str, object], summary["rolling_60_minutes"])
        if self.entity_description.key == "pointt_api_requests_last_hour":
            request_keys = (
                "requests_successful",
                "requests_failed",
                "success_rate_percent",
                "retry_attempts",
                "fallback_requests",
                "rate_limit_events",
                "requests_by_type",
                "responses_by_http_status",
                "outcomes",
                "bulk_items_total",
                "bulk_items_successful",
                "bulk_items_failed",
                "bulk_items_parse_failed",
            )
            return {key: rolling[key] for key in request_keys}
        latency_keys = (
            "successful_response_time_samples",
            "p95_successful_response_time_ms",
            "maximum_successful_response_time_ms",
            "latest_response_time_ms",
        )
        return {key: rolling[key] for key in latency_keys}


class BoschBuderusNextHolidaySensor(
    CoordinatorEntity[BoschBuderusDataUpdateCoordinator], SensorEntity
):
    """Show the start of the current or next configured holiday period."""

    _attr_has_entity_name = True
    _attr_translation_key = "next_holiday"
    _attr_device_class = SensorDeviceClass.TIMESTAMP

    def __init__(self, coordinator: BoschBuderusDataUpdateCoordinator) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"{coordinator.gateway.gateway_id}:next_holiday"

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        # X120: the next holiday changes when one ends, without new readings.
        self.async_on_remove(
            follow_clock(self.coordinator, self._handle_coordinator_update)
        )

    @property
    def available(self) -> bool:
        # Display only: the holiday readings within their validity limit, as
        # for any other reading, also while a cloud cycle fails.
        return any(is_holiday_resource_path(path) for path in self._available_resources)

    @property
    def native_value(self) -> datetime | None:
        period = self._next_period
        return period.start if period is not None else None

    @property
    def extra_state_attributes(self) -> dict[str, object]:
        period = self._next_period
        if period is None:
            return {}
        now = datetime.now(UTC)
        return {
            "end": period.end.isoformat(),
            "active": period.start <= now < period.end,
            "all_day": period.all_day,
        }

    @property
    def device_info(self) -> DeviceInfo:
        return device_info_for_resource(self.coordinator, "/gateway")

    @property
    def _available_resources(self) -> dict[str, Resource]:
        return self.coordinator.displayed_holiday_resources()

    @property
    def _state(self) -> HolidayState:
        return parse_holiday_state(
            self._available_resources,
            fallback_timezone=dt_util.get_default_time_zone(),
            timezones=self.coordinator.holiday_timezones,
        )

    @property
    def _next_period(self) -> HolidayPeriod | None:
        now = datetime.now(UTC)
        return next(
            (period for period in self._state.periods if period.end > now), None
        )


class _BoschBuderusFaultCountSensor(
    CoordinatorEntity[BoschBuderusDataUpdateCoordinator], SensorEntity
):
    """Common behavior for bounded fault and notification counters."""

    _attr_has_entity_name = True

    def __init__(self, coordinator: BoschBuderusDataUpdateCoordinator) -> None:
        super().__init__(coordinator)

    @property
    def available(self) -> bool:
        faults = self.coordinator.faults
        if faults.local_authority is True:
            # Without a cloud (P49b) only a current local list gives a state.
            return faults.local_list_current
        # A failed cloud cycle keeps a held state (no answer, within its
        # validity limit) shown, like the last good value of a reading.
        return (super().available or faults.held) and faults.has_known_state

    @property
    def device_info(self) -> DeviceInfo:
        return device_info_for_resource(self.coordinator, "/gateway")


class BoschBuderusActiveFaultsSensor(_BoschBuderusFaultCountSensor):
    """Count actionable and conservatively classified unknown faults."""

    _attr_translation_key = "active_faults"

    def __init__(self, coordinator: BoschBuderusDataUpdateCoordinator) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"{coordinator.gateway.gateway_id}:active_faults"

    @property
    def native_value(self) -> int:
        return len(self.coordinator.faults.active_faults)

    @property
    def extra_state_attributes(self) -> dict[str, object]:
        tracker = self.coordinator.faults
        attributes = _fault_list_attributes(
            tracker.active_faults, self.coordinator.hass.config.language
        )
        if device_errors := tracker.device_errors:
            # B3: active entries of the room devices' own error lists, as
            # extra information; they do not count as faults.
            attributes["device_errors"] = [
                {"device": item.device, "error_type": item.error_type}
                for item in device_errors[:MAX_FAULT_ATTRIBUTES]
            ]
        return attributes


class BoschBuderusActiveNotificationsSensor(_BoschBuderusFaultCountSensor):
    """Count all active PointT notifications, including maintenance and warnings."""

    _attr_translation_key = "active_notifications"

    def __init__(self, coordinator: BoschBuderusDataUpdateCoordinator) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"{coordinator.gateway.gateway_id}:active_notifications"

    @property
    def native_value(self) -> int:
        return len(self.coordinator.faults.active)

    @property
    def extra_state_attributes(self) -> dict[str, object]:
        tracker = self.coordinator.faults
        counts = Counter(item.severity.value for item in tracker.active)
        return {
            # P01.2: the history entries are listed after the current ones.
            **_fault_list_attributes(
                tracker.listed, self.coordinator.hass.config.language
            ),
            "severity_counts": dict(sorted(counts.items())),
            "history_count": len(tracker.history),
        }


def _fault_list_attributes(
    faults: tuple[ActiveFault, ...], language: str | None
) -> dict[str, object]:
    visible = faults[:MAX_FAULT_ATTRIBUTES]
    return {
        "faults": [
            {
                "code": fault.code,
                "subcode": fault.subcode,
                "severity": fault.severity.value,
                "severity_label": fault_severity_label(fault.severity, language),
                "component": fault.component_type or "unknown",
                "first_seen": fault.first_seen_at.isoformat(),
                "occurred_at": (
                    fault.occurred_at.isoformat() if fault.occurred_at else None
                ),
                "time_source": fault.time_source.value,
                "summary": fault_summary(fault, language),
                **(
                    {"code_search_url": url}
                    if (url := fault_code_search_url(fault)) is not None
                    else {}
                ),
                # P01.2: who the gateway shows it to, and current or history.
                "display_level": fault.display_level,
                "state": "history" if fault.history else "active",
                # U-02: a warning only because its class is unknown.
                **({"class_unknown": True} if fault.class_unknown else {}),
                # U-03: an unknown activity flag of a current entry.
                **({"unknown_act": fault.unknown_act} if fault.unknown_act else {}),
            }
            for fault in visible
        ],
        "truncated": len(faults) > len(visible),
        "status": (
            fault_summary(current, language)
            if (current := next((item for item in faults if not item.history), None))
            else no_active_faults_label(language)
        ),
    }


def build_sensor_descriptions(
    resources: Mapping[str, Resource],
    *,
    rrc_plant: bool = False,
    icom: bool = False,
    context: Mapping[str, Resource] | None = None,
) -> tuple[BoschBuderusSensorEntityDescription, ...]:
    """Build stable scalar descriptions from the discovered resource shapes.

    ``rrc_plant``: the gateway is an RRC controller; its contracts may
    promote, name, categorise or mirror generic sensors (S11).
    ``icom``: the gateway is an iCom gateway; its temperatures reported
    without a unit are read in °C (``implied_unit``).
    ``context``: the resources of the whole plant where ``resources`` hold
    only part of them (the readings available now); with them they decide
    which collections repeat others (``plant_repeated_collections``).
    """
    if icom:
        resources = _with_icom_units(resources)
    descriptions: list[BoschBuderusSensorEntityDescription] = []
    unknown_descriptions: list[BoschBuderusSensorEntityDescription] = []
    # RV095 m16: a heat source's collections that repeat the gateway's.
    repeated = plant_repeated_collections(resources, context or {})
    for resource in resources.values():
        if not supports_entity(
            resource, **rrc_kwargs(rrc_plant)
        ) and not is_opt_in_diagnostic_resource(resource.path):
            if (
                (
                    unknown := unknown_entity_kind(
                        resource,
                        text=not rrc_plant and not icom,
                        **rrc_kwargs(rrc_plant),
                    )
                )
                is not None
                and not _reserved_by_known(resource.path)
                and not (
                    rrc_plant
                    and unknown == UNKNOWN_TEXT
                    and _rrc_text_shown_elsewhere(resource)
                )
            ):
                unknown_descriptions.append(_unknown_description(resource, unknown))
            continue
        if not rrc_plant and is_zone_radio_connection_lost(resource.path):
            continue  # its own entity (zone_radio_devices), same unique id
        if rrc_plant and rrc_contract_device_room.DEVICE_NAME.fullmatch(resource.path):
            continue  # R-10: Base64; its text entity and the device show it
        if is_start_counter_path(resource.path):
            assessment = assess_start_counter(resource)
            descriptions.extend(
                replace(description, entity_registry_enabled_default=False)
                # C4 (revised): pool starts always exist, disabled by default.
                # A part absent from the reading this entity is created from
                # is created disabled as well; registered entities keep the
                # user's choice.
                if key == OPTIONAL_START_COUNTER_KEY
                or not assessment.part_reported(key)
                else description
                for key, _ in assessment.readings
                for description in (
                    _description(resource, key, "value" if key is None else "nested"),
                )
            )
            continue
        if is_switch_program_path(resource.path):
            descriptions.append(_switch_program_description(resource))
            continue
        if resource.path == system_update.REPORT_PATH:
            descriptions.append(_update_report_description(resource))
            continue
        if is_runtime_path(resource.path):
            descriptions.extend(
                _description(resource, key, "value" if key is None else "nested")
                for key, _ in assess_runtime(resource).readings
            )
            continue
        if resource.path == "/system/info":
            descriptions.append(_description(resource, None, "system_info"))
            continue
        if resource.path == WIZARD_STEPS_PATH:
            # L-46: the completed setup steps as one text (disabled).
            descriptions.append(_description(resource, None, "wizard_steps"))
            continue
        if resource.path == "/heatSources/actualHeatDemand":
            # A list of demands is one state; a number (a percentage) is a
            # measurement. Both keep the unique ID of the list.
            descriptions.append(
                _description(
                    resource,
                    "values",
                    "value" if _heat_demand_is_number(resource) else "heat_demand",
                )
            )
            continue
        if resource.path == "/system/variableTariff/supportStatus":
            descriptions.append(_description(resource, "values", "enum_values"))
            continue
        if resource.path == tariff_prices.PRICE_INFO_PATH and (
            resource.has_values or resource.metadata.resource_type == "stringMap"
        ):
            # F-07: a list of entries; any other shape stays a plain reading.
            descriptions.extend(_price_info_descriptions(resource))
            continue
        if resource.path == tariff_prices.PRICE_LEVEL_PATH:
            # L-44: the number keeps its sensor; the level comes next to it.
            descriptions.append(_description(resource, None, "value"))
            descriptions.append(_price_level_description(resource))
            continue
        if resource.path.endswith("/name") and (
            not isinstance(resource.value, str)
            or configured_device_name(resource.value) is None
        ):
            continue
        if resource.metadata.resource_type == "emonValue" and "/emon/" in resource.path:
            if resource.path not in repeated:
                descriptions.extend(_energy_descriptions(resource, resources))
            continue

        if is_operation_setpoints(resource.path):
            # F-05: one temperature per use, in either form of the list.
            descriptions.extend(
                _description(resource, key, "nested") for key in setpoints(resource)
            )
            continue
        known_keys = _known_value_keys(resource.path)
        nested_keys = _nested_scalar_keys(resource.value, include_booleans=False)
        if not nested_keys and resource.values:
            nested_keys = _values_scalar_keys(resource, include_booleans=False)
        nested_keys = tuple(dict.fromkeys((*known_keys, *nested_keys)))
        if nested_keys:
            descriptions.extend(
                _description(resource, key, "nested") for key in nested_keys
            )
        elif resource.values:
            descriptions.append(_description(resource, "values", "values"))
        elif (
            resource.has_value
            or resource.metadata.resource_type in {"floatValue", "stringValue"}
        ) and not _is_boolean_resource(resource):
            descriptions.append(_description(resource, None, "value"))
    pressure = resources.get(_SYSTEM_PRESSURE_PATH)
    pressure_range = resources.get(_SYSTEM_PRESSURE_RANGE_PATH)
    if (
        pressure is not None
        and _pressure_number(pressure.value) is not None
        and pressure_range is not None
        and _pressure_limits(pressure_range) is not None
        and _pressure_units_agree(pressure, pressure_range)
    ):
        descriptions.append(_pressure_status_description())
    descriptions.extend(_dew_point_descriptions(resources))
    # P22.1: a circuit that reports its supply temperature under both names
    # shows it once, from the usual name.
    usual = {
        item.unique_key
        for item in descriptions
        if not is_supply_alias(item.resource_path)
    }
    descriptions = [
        item
        for item in descriptions
        if not (is_supply_alias(item.resource_path) and item.unique_key in usual)
    ]
    if duplicates := plant_duplicate_paths(resources):
        # Totals of the only heat source and the burner status of a heat
        # pump repeat other entities: new ones are created disabled.
        descriptions = [
            replace(item, entity_registry_enabled_default=False)
            if item.resource_path in duplicates
            else item
            for item in descriptions
        ]
    # An unknown resource never takes the ID of a known entity.
    taken_keys = {item.unique_key for item in descriptions}
    for item in unknown_descriptions:
        if item.unique_key in taken_keys:
            _LOGGER.debug("An unknown resource shares a known entity's ID; skipped")
            continue
        taken_keys.add(item.unique_key)
        descriptions.append(item)
    descriptions = [_time_of_day(item) for item in descriptions]
    if rrc_plant:
        descriptions = [
            _local_state(_rrc_presentation(item, resources.get(item.resource_path)))
            for item in descriptions
        ]
    else:
        descriptions = [
            _local_state(_appliance_flag(_gateway_access(item)))
            for item in descriptions
        ]
    return tuple(
        _unique_text_names(
            descriptions, plant=(*resources, *(context or {})), rrc_plant=rrc_plant
        )
    )


def _unique_text_names(
    descriptions: list[BoschBuderusSensorEntityDescription],
    *,
    plant: Iterable[str],
    rrc_plant: bool,
) -> list[BoschBuderusSensorEntityDescription]:
    """FX2 (m3): a free text below a part of its group ("thermalDisinfect")
    whose name another reading of its group has already is named with that
    part ("Thermal disinfect - State", with an en dash), so Home Assistant
    gives no entity ID with "_2". Only free texts (new in 0.9.5): every
    other entity keeps its name.

    RVB F3: the other names are those of every path of the plant
    (``plant``: the resources and the context), not only of the readings
    available now, so a text found while its namesake cannot be read gets
    the same name as at the next start."""
    deep: dict[str, str] = {}
    for item in descriptions:
        if item.value_kind == "unknown_text":
            group, parts = path_below_group(item.resource_path)
            if len(parts) > 1:
                deep[item.resource_path] = group
    if not deep:
        return descriptions
    groups = set(deep.values())
    seen: Counter[tuple[str, str]] = Counter()
    described: set[str] = set()
    for item in descriptions:
        described.add(item.resource_path)
        group = path_below_group(item.resource_path)[0]
        if group in groups:
            seen.update(
                (group, name) for name in _plain_names(item, rrc_plant=rrc_plant)
            )
    for path in set(plant) - described:
        group = path_below_group(path)[0]
        if group in groups:
            seen.update((group, name) for name in _reading_names(path, None, rrc_plant))
    return [
        replace(
            item,
            qualified_name=True,
            name=qualified_text_name(item.resource_path, rrc_plant=rrc_plant),
        )
        if (own := deep.get(item.resource_path)) is not None
        and any(seen[own, name] > 1 for name in _plain_names(item, rrc_plant=rrc_plant))
        else item
        for item in descriptions
    ]


def _plain_names(
    item: BoschBuderusSensorEntityDescription, *, rrc_plant: bool
) -> frozenset[str]:
    """The names of a reading without its group, in German and English."""
    subkey = None if item.value_key in {None, "values"} else item.value_key
    return _reading_names(item.resource_path, subkey, rrc_plant)


@lru_cache(maxsize=4096)
def _reading_names(path: str, subkey: str | None, rrc_plant: bool) -> frozenset[str]:
    return frozenset(
        resource_name(path, subkey, language=language, rrc_plant=rrc_plant).casefold()
        for language in ("de", "en")
    )


# G3: the texts another entity, control or function of a room controller shows.
_RRC_OWN_READINGS = tuple(
    re.compile(pattern) for pattern in rrc_contract_readings.OWN_READINGS
)
# A contract's entity key for a reading entity: the reading has one of its own
# (a control is found through its write policy).
_READING_PLATFORMS = (Platform.SENSOR.value, Platform.BINARY_SENSOR.value)


def _rrc_text_shown_elsewhere(resource: Resource) -> bool:
    """G3: a text of a room controller shown by an entity, control or
    function of its own gets no generic text sensor (no second entity of
    the same reading). A setting whose reading offers no control (not
    writable, a single option) is shown nowhere else and keeps it."""
    shown = _rrc_path_shown_elsewhere(resource.path)
    if shown is None:
        return not rrc_platforms.setting_without_control(resource)
    return shown


@lru_cache(maxsize=4096)
def _rrc_path_shown_elsewhere(path: str) -> bool | None:
    """The part of ``_rrc_text_shown_elsewhere`` that only depends on the
    path, worked out once per path (FX2: the sensor list is rebuilt after
    every changed cloud cycle). None: a setting of a contract, shown
    elsewhere unless its reading offers no control."""
    if any(pattern.fullmatch(path) for pattern in _RRC_OWN_READINGS):
        return True
    if rrc_contracts.is_mirror(path) or any(
        rrc_contracts.entity_key(path, platform) is not None
        for platform in _READING_PLATFORMS
    ):
        return True
    return None if rrc_contracts.contract_for(path) is not None else False


def _time_of_day(
    description: BoschBuderusSensorEntityDescription,
) -> BoschBuderusSensorEntityDescription:
    """G1 and G3 (GA095 question 4 = B): a start time in minutes after
    midnight is a time of day ("03:30"), with the minutes as an attribute,
    never a duration: no unit, device class or statistics."""
    if (
        description.value_key is not None
        or description.value_kind not in ("value", "unknown_number")
        or not time_of_day.is_time_of_day_path(description.resource_path)
    ):
        return description
    return replace(
        description,
        value_kind="time_of_day",
        value_scale=1.0,
        native_unit_of_measurement=None,
        device_class=None,
        state_class=None,
        options=None,
        translation_key=None,
        suggested_display_precision=None,
    )


def _text_reading(value: object) -> str | None:
    """G1 and G3: a free text as it is sent, by the rule of every free text
    (``shown_text``: bounded, without control characters); on or off (also
    true or false, in any case) as its translated state. Unknown for an
    empty text or another type."""
    if not isinstance(value, str):
        return None
    if (text := shown_text(value)) is None:
        return None
    return _ON_OFF_TEXTS.get(text.casefold(), text)


def _rrc_unit_fits(
    coordinator: BoschBuderusDataUpdateCoordinator, resource: Resource
) -> bool:
    """Whether a reading is in a unit an RRC contract shows it in; True for
    a path without such units and on every other gateway."""
    units = rrc_contracts.units(resource.path)
    if not units or not context_of(coordinator).rrc_plant:
        return True
    return canonical_unit(resource.metadata.unit) in {
        canonical_unit(unit) for unit in units
    }


def _with_icom_units(resources: Mapping[str, Resource]) -> dict[str, Resource]:
    """S-10: the resources with the unit an iCom gateway implies."""
    found: dict[str, Resource] = {}
    for path, resource in resources.items():
        unit = implied_unit(resource.path, resource.metadata.unit, icom=True)
        found[path] = (
            resource
            if unit == resource.metadata.unit
            else replace(resource, metadata=replace(resource.metadata, unit=unit))
        )
    return found


# The installer access, the installer write access and the logging consent of
# an iCom gateway: on or off, in any case and also as true or false, is a
# translated state; another text shows as reported (like the apps), so these
# sensors have no list of options that would make it unknown.
GATEWAY_ACCESS_PATHS = frozenset(
    {
        "/gateway/instAccess",
        "/gateway/instWriteAccess",
        "/gateway/logging/userAcceptance",
    }
)
_ON_OFF_TEXTS = {"on": "on", "off": "off", "true": "on", "false": "off"}
# RVB F2: the state key of a text shown as reported: only on and off are
# translated, every other text ("stop", "active" ...) shows as sent.
ON_OFF_TEXT_KEY = "on_off_text"


def _gateway_access(
    description: BoschBuderusSensorEntityDescription,
) -> BoschBuderusSensorEntityDescription:
    """The state texts of on and off for the gateway access readings."""
    if (
        description.value_kind != "value"
        or description.resource_path not in GATEWAY_ACCESS_PATHS
    ):
        return description
    return replace(
        description,
        device_class=None,
        options=None,
        translation_key=ON_OFF_TEXT_KEY,
    )


def gateway_access_state(value: str) -> str | None:
    """On or off as its state key, another text as reported (by the rule of
    every free text, ``shown_text``)."""
    return _text_reading(value)


def _appliance_flag(
    description: BoschBuderusSensorEntityDescription,
) -> BoschBuderusSensorEntityDescription:
    """X117: the maintenance request and the locking fault of the appliance
    read "true" or "false": shown as on or off (a room controller has
    entities of its own for them)."""
    if description.value_kind != "value" or not re.fullmatch(
        APPLIANCE_FLAG_PATTERN, description.resource_path
    ):
        return description
    return replace(
        description,
        value_kind="unknown_flag",
        device_class=SensorDeviceClass.ENUM,
        options=["on", "off"],
        native_unit_of_measurement=None,
        state_class=None,
        translation_key="on_off_state",
    )


def _update_report_description(
    resource: Resource,
) -> BoschBuderusSensorEntityDescription:
    """P19-F4: the result of the system's last software update, disabled;
    never a value of the report as its state (``system_update``)."""
    return replace(
        _description(resource, None, "value"),
        value_kind="update_report",
        device_class=SensorDeviceClass.ENUM,
        options=list(system_update.REPORT_STATES),
        translation_key="update_status",
        native_unit_of_measurement=None,
        state_class=None,
        value_scale=1.0,
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
        suggested_display_precision=None,
    )


def _local_state(
    description: BoschBuderusSensorEntityDescription,
) -> BoschBuderusSensorEntityDescription:
    """P19-F1: a power constraint state from the cloud takes the reviewed
    definition of the same local reading (X117): states, texts, default
    enablement and category (``power_constraint_states``)."""
    if (
        description.value_kind != "value"
        or (found := power_constraint_states.definition(description.resource_path))
        is None
    ):
        return description
    return replace(
        description,
        value_kind="local_state",
        device_class=SensorDeviceClass.ENUM,
        options=list(found.options),
        translation_key=found.translation_key,
        native_unit_of_measurement=None,
        state_class=None,
        value_scale=1.0,
        entity_category=EntityCategory.DIAGNOSTIC if diagnostic(found) else None,
        entity_registry_enabled_default=found.enabled,
    )


def _rrc_presentation(
    description: BoschBuderusSensorEntityDescription,
    resource: Resource | None = None,
) -> BoschBuderusSensorEntityDescription:
    """Apply an RRC contract's choices to a generic sensor (W1 to W6)."""
    presented = generic_presentation(description, Platform.SENSOR, resource)
    path = presented.resource_path
    if (
        presented.entity_category is EntityCategory.DIAGNOSTIC
        and icom_local_reading(path) is not None
        and rrc_contracts.is_understood(path)
        and rrc_contracts.category(path) is None
    ):
        # P98: a reading the catalog names for iCom systems (the supply
        # temperature setpoint of a circuit) stays a main reading of the
        # room controller, as its contract has it.
        presented = replace(presented, entity_category=None)
    if presented.entity_category is EntityCategory.CONFIG:
        # G3: the category of a setting's control (the start time of the
        # thermal disinfection): a sensor can only be a diagnostic one, Home
        # Assistant refuses a configuration sensor.
        presented = replace(presented, entity_category=EntityCategory.DIAGNOSTIC)
    if (
        presented.translation_key is None
        and presented.value_kind == "value"
        and re.fullmatch(rrc_contract_readings.SPLASH_SCREEN, path)
    ):
        # L-21: the splash screen keeps the state texts it had as a free
        # text before its selection came (only on and off translated).
        presented = replace(presented, translation_key=ON_OFF_TEXT_KEY)
    if presented.value_kind == "value" and (
        rrc_contracts.is_true_false_setting(path)
        or any(
            re.fullmatch(pattern, path)
            for pattern in rrc_contract_devices.TRUE_FALSE_READINGS
        )
    ):
        # A setting read as "true" or "false" (child lock, away mode, the
        # repeater function ...): shown as on or off, like its switch; where
        # it is not writable, this reading is the only place it shows. A
        # reading with a key of its own keeps it (its states say on and off).
        return replace(
            presented,
            value_kind="unknown_flag",
            device_class=SensorDeviceClass.ENUM,
            options=["on", "off"],
            translation_key=presented.translation_key or "on_off_state",
        )
    return presented


def _pressure_status_description() -> BoschBuderusSensorEntityDescription:
    """Describe the derived status only available with validated thresholds."""
    return BoschBuderusSensorEntityDescription(
        key="system_pressure_status",
        name="System pressure status (calculated)",
        resource_path=_SYSTEM_PRESSURE_PATH,
        value_kind="pressure_status",
        value_key="pressure_status",
        unique_key="system_pressure_status",
        device_class=SensorDeviceClass.ENUM,
        options=list(_PRESSURE_STATUS_OPTIONS),
        translation_key="pressure_status",
    )


def _dew_point_descriptions(
    resources: Mapping[str, Resource],
) -> tuple[BoschBuderusSensorEntityDescription, ...]:
    """Describe one calculated dew-point sensor per complete circuit pair."""
    descriptions: list[BoschBuderusSensorEntityDescription] = []
    for temperature_path in sorted(resources):
        match = DEW_POINT_TEMPERATURE.fullmatch(temperature_path)
        if match is None:
            continue
        humidity_path = f"{match[1]}/{DEW_POINT_HUMIDITY_LEAF}"
        temperature = resources[temperature_path]
        humidity = resources.get(humidity_path)
        if (
            humidity is None
            or not supports_entity(temperature)
            or not supports_entity(humidity)
        ):
            continue
        key = f"heatingCircuits:{match.group('circuit')}:{DEW_POINT_KEY}"
        descriptions.append(
            BoschBuderusSensorEntityDescription(
                key=key,
                name="Dew point (calculated)",
                resource_path=temperature_path,
                secondary_resource_path=humidity_path,
                value_kind="dew_point",
                value_key="calculated_dew_point",
                unique_key=key,
                native_unit_of_measurement=UnitOfTemperature.CELSIUS,
                device_class=SensorDeviceClass.TEMPERATURE,
                state_class=SensorStateClass.MEASUREMENT,
                translation_key="calculated_dew_point",
                suggested_display_precision=1,
            )
        )
    return tuple(descriptions)


def _energy_descriptions(
    resource: Resource, resources: Mapping[str, Resource] | None = None
) -> list[BoschBuderusSensorEntityDescription]:
    keys = set(_energy_values(resource))
    if not keys and (
        resource.path
        in {
            "/heatSources/emon/totalConsumption",
            "/heatSources/emon/chConsumption",
            "/heatSources/emon/dhwConsumption",
            "/heatSources/emon/coolingConsumption",
            "/heatSources/emon/poolConsumption",
        }
        or re.fullmatch(r"/heatSources/hs[^/]+/emon/totalConsumption", resource.path)
    ):
        keys.update(("compressor", "eheater", "outputProduced"))
    elif not keys and re.fullmatch(
        r"/heatSources/hs[^/]+/emon/(?:ch|dhw)Consumption", resource.path
    ):
        # RV095 STATS 3: before its first values, a heat pump's collection
        # of a mode gets the parts a heat pump reports there; a heater part
        # (and the electricity total) follows with values that report it,
        # never as sensors that stay unknown.
        keys.update(("compressor", "outputProduced"))
    derived_keys = {"electricity", "environmental_energy", "total_electricity"}
    descriptions = [
        _description(resource, key, "nested") for key in sorted(keys - derived_keys)
    ]
    complete_electricity = {"compressor", "eheater"}.issubset(keys)
    if "/emon/" in resource.path and ("electricity" in keys or complete_electricity):
        descriptions.append(
            _description(resource, "total_electricity", "total_electricity")
        )
    if has_environmental_energy(resource.path) and (
        {"compressor", "eheater", "outputProduced"}.issubset(keys)
        or _heat_pump_counters_offered(resource.path, resources or {})
    ):
        description = _description(
            resource,
            "environmental_energy",
            "environmental_energy",
        )
        if resource.path not in ENVIRONMENTAL_ENABLED_BY_DEFAULT:
            description = replace(description, entity_registry_enabled_default=False)
        descriptions.append(description)
    return descriptions


def _heat_pump_counters_offered(path: str, resources: Mapping[str, Resource]) -> bool:
    """X112: a gateway collection without its own electricity parts (a hybrid
    system's, which counts the boiler) gets its environmental energy from the
    heat pump's own counters of the same mode, where the plant offers them."""
    for mode, collection in _GATEWAY_COLLECTIONS.items():
        if collection == path:
            return heat_pump_counters_offered(resources, mode)
    return False


def _switch_program_description(
    resource: Resource,
) -> BoschBuderusSensorEntityDescription:
    """Describe one program: the level, or the temperature, it schedules now.

    D9: enabled by default where the gateway reports the program writable
    (the target of the action ``set_switch_points``).
    """
    kind = switch_program_sensor.sensor_kind(resource)
    return replace(
        _description(resource, None, "switch_program"),
        native_unit_of_measurement=UnitOfTemperature.CELSIUS if kind.numeric else None,
        device_class=(
            SensorDeviceClass.TEMPERATURE if kind.numeric else SensorDeviceClass.ENUM
        ),
        state_class=None,
        options=switch_program_sensor.options(resource, kind.translation_key),
        translation_key=kind.translation_key,
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=switch_program_sensor.enabled_by_default(
            resource
        ),
    )


def _description(
    resource: Resource,
    value_key: str | None,
    value_kind: ValueKind,
) -> BoschBuderusSensorEntityDescription:
    path = resource.path
    # P22.1: the short name of a circuit's supply temperature keeps the ID
    # of the usual one.
    key = _LEGACY_KEYS.get((path, value_key)) or _semantic_key(
        canonical_supply_path(path), value_key
    )
    unit, device_class, state_class, scale = _measurement_attributes(
        resource, value_key
    )
    if value_kind == "environmental_energy" or (
        value_key == "outputProduced" and is_energy_collection(resource)
    ):
        # Net totals: this one may fall when its input counters update at
        # different times, and the produced heat falls while the heat pump
        # defrosts, as it takes heat back from the heating water. A decrease
        # is not evidence of a new meter cycle.
        state_class = SensorStateClass.TOTAL
    if _VENTILATION_LEVEL.fullmatch(path):
        state_class = None  # a setting without statistics, as in 0.9.4
    enum_translation_key = _enum_translation_key(resource, value_key)
    enum_options = (
        _enum_options(resource, enum_translation_key)
        if enum_translation_key is not None
        else None
    )
    if enum_translation_key == "softener_regeneration_phase":
        enum_options = list(PHASES)
    if enum_options is not None:
        # A state from a list of options has no unit: Home Assistant does not
        # add a sensor with a unit and the device class enum.
        device_class = SensorDeviceClass.ENUM
        unit, state_class, scale = None, None, 1.0
    category = _entity_category(resource)
    if rrc.scalar_field(path):
        category = None
        if rrc.scalar_field(path) in rrc.TEMPERATURES:
            unit, device_class, state_class, scale = (
                UnitOfTemperature.CELSIUS,
                SensorDeviceClass.TEMPERATURE,
                SensorStateClass.MEASUREMENT,
                1.0,
            )
    if is_additional_app_scalar(path) and not path.endswith("/dhwType"):
        category = None
    if softener_capability(path) is not None:
        category = None
    display_subkey = None if value_key in {None, "values"} else value_key
    name = (
        _total_electricity_name(path)
        if value_kind == "total_electricity"
        else resource_name(path, "environmental_energy")
        if value_kind == "environmental_energy"
        else resource_name(path, display_subkey)
    )
    return BoschBuderusSensorEntityDescription(
        key=key,
        name=name,
        resource_path=path,
        value_kind=value_kind,
        value_key=value_key,
        value_scale=scale,
        unique_key=key,
        native_unit_of_measurement=unit,
        device_class=device_class,
        state_class=state_class,
        options=enum_options,
        translation_key=enum_translation_key,
        entity_category=category,
        entity_registry_enabled_default=(
            entity_enabled_by_default(path)
            and not is_opt_in_diagnostic_resource(path)
            # A humidity placeholder: no sensor behind it. A sensor that
            # exists keeps its settings; only a new one starts disabled.
            and not is_placeholder(resource)
        ),
        suggested_display_precision=2 if unit == UnitOfEnergy.KILO_WATT_HOUR else None,
    )


def _price_info_descriptions(
    resource: Resource,
) -> tuple[BoschBuderusSensorEntityDescription, ...]:
    """F-07: one sensor per part of the price entry valid now, under the
    unique IDs of the parts; the current price enabled, the others disabled."""
    keys = tuple(
        dict.fromkeys(
            (
                *tariff_prices.ENTRY_KEYS,
                *_values_scalar_keys(resource, include_booleans=False),
            )
        )
    )
    descriptions: list[BoschBuderusSensorEntityDescription] = []
    for key in keys:
        base = _description(resource, key, "nested")
        unit = device_class = state_class = None
        options: list[str] | None = None
        translation_key: str | None = None
        if key == tariff_prices.PRICE_KEY:
            unit = hybrid_controls.display_unit(resource.metadata.unit)
            state_class = SensorStateClass.MEASUREMENT
        elif key == tariff_prices.INDICATION_KEY:
            device_class = SensorDeviceClass.ENUM
            options = list(tariff_prices.LEVELS)
            translation_key = tariff_prices.INDICATION_TRANSLATION_KEY
        elif key == tariff_prices.STATUS_KEY:
            device_class = SensorDeviceClass.ENUM
            options = list(tariff_prices.STATUSES)
            translation_key = tariff_prices.STATUS_TRANSLATION_KEY
        elif key in tariff_prices.TIME_KEYS:
            device_class = SensorDeviceClass.TIMESTAMP
        descriptions.append(
            replace(
                base,
                value_kind="price_info",
                native_unit_of_measurement=unit,
                device_class=device_class,
                state_class=state_class,
                options=options,
                translation_key=translation_key,
                value_scale=1.0,
                # Premise 1: the current price is enabled by default.
                entity_registry_enabled_default=key == tariff_prices.PRICE_KEY,
            )
        )
    return tuple(descriptions)


def _price_level_description(resource: Resource) -> BoschBuderusSensorEntityDescription:
    """L-44: the current price category as low, neutral or high."""
    return replace(
        _description(resource, tariff_prices.LEVEL_SUBKEY, "price_level"),
        native_unit_of_measurement=None,
        device_class=SensorDeviceClass.ENUM,
        state_class=None,
        options=list(tariff_prices.LEVELS),
        translation_key=tariff_prices.LEVEL_TRANSLATION_KEY,
        value_scale=1.0,
    )


def _reserved_by_known(path: str) -> bool:
    """An unknown child whose ID is a part of a known multipart reading
    (for example ``.../numberOfStarts/ch``): it never takes that ID.

    The switch of the tariff optimization of an iCom gateway shows as its
    own binary sensor (``variable_tariff_entities``); a generic sensor
    would only repeat it."""
    parent, _, leaf = path.rpartition("/")
    return (
        path == TARIFF_ENABLE_PATH
        or (is_start_counter_path(parent) and leaf in START_COUNTER_KEYS)
        or is_runtime_path(parent)
        or "/emon/" in path
        or leaf in _known_value_keys(parent)
    )


_UNKNOWN_KINDS: dict[str, ValueKind] = {
    UNKNOWN_NUMBER: "unknown_number",
    UNKNOWN_ENUM: "unknown_enum",
    "flag": "unknown_flag",
    UNKNOWN_TEXT: "unknown_text",
}

# The run time of a ventilation unit only grows: a growing total, as the same
# reading from the local access, so that entity can continue as this one.
_VENTILATION_RUN_TIME = re.compile(r"^/ventilation/zone[^/]+/applianceRunTime$")
# P69: the spellings of a speed in revolutions per minute.
_SPEED_UNITS = frozenset({"rpm", "RPM", "1/min"})
# G1: the air flow of each level of a ventilation unit, a setting: shown in
# the unit it is reported in (%, on some units m³/h), without long-term
# statistics, as in 0.9.4 (RV095B FX7 nit 2).
_VENTILATION_LEVEL = re.compile(r"^/ventilation/[^/]+/ventilationLevels/[^/]+$")
_AIR_FLOW_UNITS = frozenset({"m3/h", "m³/h"})


def _unknown_description(
    resource: Resource, kind: str
) -> BoschBuderusSensorEntityDescription:
    """Create-all: a read-only, disabled diagnostic sensor of an unknown
    resource, under the same unique ID a known one would get."""
    description = _description(resource, None, "value")
    unit = device_class = None
    options: list[str] | None = None
    translation_key: str | None = None
    scale = 1.0
    state_class: SensorStateClass | None = None
    if kind == UNKNOWN_NUMBER:
        # Only mapped units: an unknown one is not shown (the number is). A
        # mapped unit comes with its conversion (for example kBtu to kWh),
        # applied like for a known reading. Unit and kind are fixed when the
        # entity is created: a later unit change shows after a restart.
        unit, device_class, _, scale = _measurement_attributes(resource, None)
        if (
            device_class is SensorDeviceClass.DURATION
            and _VENTILATION_RUN_TIME.fullmatch(resource.path)
        ):
            state_class = SensorStateClass.TOTAL_INCREASING
    elif kind == UNKNOWN_TEXT:
        # G1 and G3 (decision 3 B): the text as reported, no unit, no state
        # list; only on and off show translated (a state key without options).
        translation_key = ON_OFF_TEXT_KEY
    elif kind == UNKNOWN_ENUM:
        options = list(
            dict.fromkeys(
                key
                for item in resource.metadata.allowed_values
                if (key := state_key(item)) is not None
            )
        )[:MAX_STATES]
        device_class = SensorDeviceClass.ENUM
    else:
        options, device_class = ["on", "off"], SensorDeviceClass.ENUM
        translation_key = "on_off_state"
    return replace(
        description,
        value_kind=_UNKNOWN_KINDS[kind],
        value_scale=scale,
        native_unit_of_measurement=unit,
        device_class=device_class,
        state_class=state_class,
        options=options,
        translation_key=translation_key,
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
        suggested_display_precision=None,
    )


# Sensors that combine several readings keep following the last cloud cycle.
_COMBINED_VALUE_KINDS = frozenset({"dew_point", "pressure_status"})
# X16: kinds that show one resource alone (see ``_local_pass_untouched``).
_LOCAL_GATED_KINDS = frozenset(
    {
        "value",
        "nested",
        "enum_values",
        "values",
        "system_info",
        "unknown_number",
        "unknown_enum",
        "unknown_flag",
        "unknown_text",
        "time_of_day",
        "heat_demand",
        "local_state",
        "update_report",
    }
)

# Optional per-source entities (P18): only single, paired readings.
SOURCES = ("local", "cloud")
_SOURCE_SUFFIX = {
    "de": {"local": "lokal", "cloud": "Cloud"},
    "en": {"local": "local", "cloud": "cloud"},
}


def sensor_unique_suffix(description: BoschBuderusSensorEntityDescription) -> str:
    """The unique ID of a resource sensor after ``<gateway>:``."""
    legacy = _LEGACY_KEYS.get((description.resource_path, description.value_key))
    return f"gateway:{legacy}" if legacy is not None else description.unique_key


def source_entity_eligible(description: object) -> bool:
    """A single paired reading that is not a counter and not combined."""
    from .local_selection import eligible_path

    path = getattr(description, "resource_path", None)
    return (
        isinstance(path, str)
        and eligible_path(path)
        and getattr(description, "value_kind", "value") in ("value", None)
        and getattr(description, "value_key", None) is None
    )


def shown_source(
    coordinator: BoschBuderusDataUpdateCoordinator,
    description: object,
    snapshot: ResourceSnapshot | None,
) -> str | None:
    """``local`` or ``cloud`` for a paired reading with a local access (P18)."""
    from .coordinator import SnapshotSource
    from .local_selection import LOCAL_STAND_INS
    from .observations import pair_for_path

    selection = coordinator.local_selection
    path = getattr(description, "resource_path", None)
    if (
        selection is None
        or snapshot is None
        or not snapshot.available
        or not isinstance(path, str)
        or getattr(description, "value_kind", "value") in _COMBINED_VALUE_KINDS
        or (pair_for_path(path) is None and path not in LOCAL_STAND_INS)
        or not selection.has_local_access
    ):
        return None
    return "local" if snapshot.source is SnapshotSource.LOCAL else "cloud"


def source_suffix(hass: object, source: str) -> str:
    language = str(getattr(getattr(hass, "config", None), "language", "en"))
    return localize(
        language, _SOURCE_SUFFIX["de"][source], _SOURCE_SUFFIX["en"][source]
    )


class BoschBuderusSensor(
    StateTwinName,
    HeldCapabilities,
    CoordinatorEntity[BoschBuderusDataUpdateCoordinator],
    SensorEntity,
):
    """Represent one scalar value from a discovered PointT resource."""

    _attr_has_entity_name = True
    entity_description: BoschBuderusSensorEntityDescription
    # O32: inputs and constants of the dew-point calculation are shown, but
    # not recorded with every state change.
    _unrecorded_attributes = frozenset(
        {
            "source_room_temperature_c",
            "source_relative_humidity_percent",
            "calculation_method",
            "magnus_a",
            "magnus_b_c",
            # F-07: the price list of the day, shown but not recorded.
            "prices_today",
            # OA-11c (NFR-LE-07): the access a paired reading is shown from
            # changes with every reading the other access fills in.
            "source",
        }
    )
    # O22: rarely used helpers; an instance sets its own value when needed.
    _unknown_enum_values: set[str] | None = None
    _unknown_enum_warning_logged = False
    _contract_changes: set[str] | None = None
    _switch_timer: CALLBACK_TYPE | None = None
    _last_switch_level: str | float | None = None
    _exchange_guard: ExchangeCounterGuard | None = None
    _monotonic: counter_monotonic.MonotonicCounter | None = None
    # O30: the unit of the last reading, kept while there is none.
    _held_unit: str | None = None

    def __init__(
        self,
        coordinator: BoschBuderusDataUpdateCoordinator,
        description: BoschBuderusSensorEntityDescription,
    ) -> None:
        super().__init__(coordinator)
        self.entity_description = description
        language = coordinator.hass.config.language
        display_subkey = (
            None if description.value_key in {None, "values"} else description.value_key
        )
        boiler_heat = self._boiler_heat()
        if description.value_kind == "total_electricity":
            # P15.2: the boiler's own electricity is its auxiliary electricity.
            display_name = resource_name(
                description.resource_path,
                "boiler_auxiliary_electricity"
                if self._boiler_electricity()
                else "electricity",
                language=language,
            )
        elif description.value_kind == "environmental_energy":
            display_name = resource_name(
                description.resource_path,
                "environmental_energy",
                language=language,
            )
        elif boiler_heat:
            # X112: on a hybrid system the gateway's heat is the boiler's.
            heat = resource_name(
                description.resource_path, PRODUCED_PART, language=language
            )
            display_name = (
                f"{localize(language, 'Kessel', 'Boiler')} \N{EN DASH} {heat}"
            )
        elif description.value_kind == "dew_point":
            display_name = localize(
                language, "Taupunkt (berechnet)", "Dew point (calculated)"
            )
        elif description.value_kind == "pressure_status":
            display_name = localize(
                language,
                "Systemdruckstatus (berechnet)",
                "System pressure status (calculated)",
            )
        elif description.qualified_name:
            display_name = qualified_text_name(
                description.resource_path,
                language=language,
                rrc_plant=context_of(coordinator).rrc_plant,
            )
        else:
            display_name = None
        self._attr_name = (
            reading_name(coordinator, description.resource_path, display_subkey)
            if display_name is None
            else grouped_entity_name(
                coordinator, description.resource_path, display_name
            )
        )
        self._attr_unique_id = (
            f"{coordinator.gateway.gateway_id}:{sensor_unique_suffix(description)}"
        )
        if description.translation_key is None and _VOLUME_FLOW.search(
            description.resource_path
        ):
            # A4: translates the measuring range attribute; the name stays.
            self._attr_translation_key = FLOW_TRANSLATION_KEY

    @property
    def options(self) -> list[str] | None:
        """Keep program enum options in sync with validated polling data."""
        if (local := self._local_state_reading()) is not None:
            return power_constraint_states.options(*local)
        if self.entity_description.value_kind != "switch_program":
            options = super().options
            if (
                options is not None
                and self.entity_description.translation_key == _SUMMER_WINTER_MODE
                and IDLE_SUMMER_STATE not in options
                and self._icom
            ):
                # P10.4: an iCom gateway also knows the summer state "idle".
                return [*options, IDLE_SUMMER_STATE]
            return options
        snapshot = self._snapshot
        if (
            snapshot is None
            or not snapshot.available
            or assess_switch_program(snapshot.resource).value_type
            not in ("level", "mixed")
            or self.entity_description.translation_key is None
        ):
            return self.entity_description.options
        return switch_program_sensor.options(
            snapshot.resource, self.entity_description.translation_key
        )

    @property
    def sourceless(self) -> bool:
        """ON-2-T5 (0f no. 26, plan 3.16): a reading only the local access had
        (``local_gap_fill``) without a source once the local access is gone
        (``lost_gap_source``), as after a reload or new start."""
        return lost_gap_source(self.coordinator, self.entity_description.resource_path)

    @property
    def available(self) -> bool:
        snapshot = self._snapshot
        # The displayed reading decides, not the last cloud cycle: a current
        # local reading or a cloud reading within its validity limit stays
        # available while the cloud fails or pauses.
        if snapshot is None or not snapshot.available:
            return False
        if self.entity_description.value_kind == "dew_point" and not (
            super().available
        ):
            # The dew point keeps the strict rule; the pressure status shows
            # its cloud inputs within their validity limit (``_reading``).
            return False
        if rrc.scalar_field(snapshot.resource.path):
            return (
                snapshot.freshness is Freshness.FRESH
                and rrc.scalar_value(snapshot.resource) is not None
            )
        if (
            softener_capability(snapshot.resource.path) is not None
            or is_additional_app_scalar(snapshot.resource.path)
            or is_runtime_path(snapshot.resource.path)
        ):
            return snapshot.freshness is Freshness.FRESH
        if self.entity_description.value_kind == "dew_point":
            secondary = self._secondary_snapshot
            return secondary is not None and secondary.available
        if self.entity_description.value_kind != "pressure_status":
            return True
        range_snapshot = self._pressure_range_snapshot
        return (
            range_snapshot is not None
            and range_snapshot.available
            and _pressure_limits(range_snapshot.resource) is not None
        )

    @property
    def native_value(self) -> str | int | float | datetime | None:
        value = self._native_reading()
        if isinstance(value, str) and len(value) > _MAX_SENSOR_STATE_LENGTH:
            # P85 (P84 #7): Home Assistant shows a longer state as unknown
            # and logs an error each time; unknown at once, without one.
            return None
        if isinstance(value, bool) or not isinstance(value, int | float):
            return value
        if (guard := self._exchange_guard) is not None:
            value = guard.value(value)
        if value is not None and (monotonic := self._monotonic) is not None:
            return monotonic.value(value)
        return value

    @property
    def last_reset(self) -> datetime | None:
        guard = self._exchange_guard
        return guard.last_reset if guard is not None else None

    def _native_reading(self) -> str | int | float | datetime | None:
        snapshot = self._snapshot
        if snapshot is None:
            return None
        resource = snapshot.resource
        description = self.entity_description
        if is_instant_zero(self.coordinator, resource.path, resource.value):
            return None
        if self._reported_off(resource):
            return None  # P10.2: the setpoint "off", not a temperature
        if resource.path == hybrid_controls.REMINDER_DATE_PATH:
            # P11.10: a date only while the reminder is on (a current reading).
            enable = self.coordinator.display_snapshot(
                hybrid_controls.REMINDER_ENABLE_PATH
            )
            if not hybrid_controls.reminder_date_shown(
                resource.value,
                enable.resource
                if enable is not None
                and enable.available
                and enable.freshness is Freshness.FRESH
                else None,
            ):
                return None
        if description.value_kind == "switch_program":
            return self._switch_program_level()
        if (local := self._local_state_reading()) is not None:
            return power_constraint_states.value(*local)
        if description.value_kind == "update_report":
            return system_update.report_state(resource)
        if description.value_kind == "price_info":
            return self._price_part(resource)
        if description.value_kind == "price_level":
            level = tariff_prices.level(resource.value)
            return None if level is None else self._validated_enum_state(level)
        if description.value_kind == "time_of_day":
            start = time_of_day.reading_minutes(
                resource.path, resource.value, resource.metadata.unit
            )
            return None if start is None else time_of_day.text(start)
        if description.value_kind == "unknown_text":
            return _text_reading(resource.value)
        if rrc.scalar_field(resource.path):
            if rrc.scalar_field(resource.path) == rrc_climate.ACTUAL and (
                rrc_climate.zone_unreachable_now(
                    self.coordinator, rrc_contract_zone.zone_root(resource.path) or ""
                )
            ):
                # F-08: a zone or communication error leaves the room
                # temperature unknown rather than a possibly outdated value.
                return None
            return rrc.display_value(resource) if self.available else None
        if is_monitor_collection(resource.path):
            return None
        if is_runtime_path(resource.path):
            if not snapshot.available or snapshot.freshness is not Freshness.FRESH:
                return None
            return assess_runtime(resource).reading(description.value_key).value
        if is_additional_app_scalar(resource.path):
            additional_value = (
                additional_app_value(resource)
                if snapshot.available and snapshot.freshness is Freshness.FRESH
                else None
            )
            if isinstance(additional_value, str) and description.translation_key:
                return self._validated_enum_state(
                    _enum_state(description.translation_key, additional_value)
                )
            return additional_value
        if softener_capability(resource.path) is not None:
            softener_state = (
                softener_value(resource)
                if snapshot.available and snapshot.freshness is Freshness.FRESH
                else None
            )
            return None if isinstance(softener_state, bool) else softener_state
        if is_start_counter_path(resource.path):
            if not snapshot.available:
                return None
            return assess_start_counter(resource).reading(description.value_key).value
        if description.value_kind == "dew_point":
            calculation = self._dew_point_calculation
            return calculation.dew_point_celsius if calculation is not None else None
        if description.value_kind == "pressure_status":
            range_snapshot = self._pressure_range_snapshot
            pressure = _pressure_number(resource.value)
            if resource.value in resource.metadata.numeric_error_values:
                pressure = None  # a declared marker ("na", "invalid" ...)
            limits = (
                _pressure_limits(range_snapshot.resource)
                if range_snapshot is not None and range_snapshot.available
                else None
            )
            if (
                pressure is None
                or limits is None
                or range_snapshot is None
                or not _pressure_units_agree(resource, range_snapshot.resource)
            ):
                return None
            return _pressure_status(pressure, limits)
        if description.value_kind == "total_electricity":
            values = _energy_values(resource)
            direct = values.get("electricity")
            if direct is not None:
                return direct
            compressor = values.get("compressor")
            auxiliary = values.get("eheater")
            if compressor is not None and compressor_is_electricity(resource):
                return compressor
            if compressor is None or auxiliary is None:
                return None
            return fsum((compressor, auxiliary))
        if description.value_kind == "environmental_energy":
            values = _energy_values(resource)
            burner_share = self._burner_share(resource)
            if burner_share or not _electricity_parts(resource):
                # X112: a collection without its own electricity parts takes
                # the heat pump's own counters as well, where they exist.
                found = self._heat_pump_environmental(resource)
                if found is not None:
                    return found[0]
                if burner_share:
                    return None
            return environmental_energy(values)
        if description.value_kind == "unknown_number":
            value = resource.value
            if (
                isinstance(value, bool)
                or not isinstance(value, int | float)
                or not isfinite(value)
                or value in resource.metadata.numeric_error_values
                or reading_placeholders.is_placeholder(
                    resource.path, resource.metadata.unit, value
                )
            ):
                return None
            scale = description.value_scale
            return value * scale if scale != 1.0 else value
        if description.value_kind == "unknown_enum":
            key = state_key(resource.value)
            return key if key in (description.options or ()) else None
        if description.value_kind == "unknown_flag":
            return flag_state(resource.value)
        if description.value_kind == "heat_demand":
            return self._validated_enum_state(_heat_demand_state(resource))
        if description.value_kind == "enum_values":
            if description.translation_key == "support_status":
                # L-45: every entry counts, in the order of the app.
                state = tariff_prices.support_state(resource)
                if state is None:
                    return None
                if state not in tariff_prices.SUPPORT_OPTIONS:
                    state = _enum_state("support_status", state)
                return self._validated_enum_state(state)
            for item in resource.values:
                if isinstance(item, str) and item:
                    return self._validated_enum_state(
                        _enum_state(description.translation_key or "", item)
                    )
            return None
        if description.value_kind == "values":
            labels = [
                str(item) for item in resource.values if item is not None and item != ""
            ]
            return ", ".join(labels) if labels else None
        if description.value_kind == "system_info":
            return _system_info_summary(resource)
        if description.value_kind == "wizard_steps":
            return wizard_steps_text(resource)
        if not _rrc_unit_fits(self.coordinator, resource):
            return None  # L-26, L-31: never shown in another unit
        if description.value_kind == "nested" and description.value_key is not None:
            value = (
                _energy_values(resource).get(description.value_key)
                if "/emon/" in resource.path
                else setpoints(resource).get(description.value_key)
                if is_operation_setpoints(resource.path)
                else _nested_value(resource, description.value_key)
            )
        else:
            value = resource.value
        scalar = _native_scalar(value)
        if isinstance(scalar, str) and (
            description.native_unit_of_measurement is not None
            or description.state_class is not None
        ):
            # A measurement now reported as text: never shown as a number,
            # even when the text looks like one (P22).
            self._contract_changed("value_type")
            return None
        if (
            isinstance(scalar, int | float)
            and not isinstance(scalar, bool)
            and scalar in resource.metadata.numeric_error_values
        ):
            return None  # the device's declared error marker, not a reading
        if (
            isinstance(scalar, int | float)
            and not isinstance(scalar, bool)
            and reading_placeholders.is_placeholder(
                resource.path,
                implied_unit(resource.path, resource.metadata.unit, icom=self._icom),
                scalar,
            )
        ):
            return None  # a placeholder (-3276.8 °C, 65535 ...), not a reading
        if (
            isinstance(scalar, int | float)
            and not isinstance(scalar, bool)
            and is_humidity_path(resource.path)
            and not plausible_humidity(scalar)
        ):
            return None  # a humidity placeholder (0, -1, 255 ...), not a reading
        if (
            isinstance(scalar, str)
            and description.resource_path in GATEWAY_ACCESS_PATHS
        ):
            return gateway_access_state(scalar)
        if isinstance(scalar, str) and description.translation_key is not None:
            scalar = _enum_state(description.translation_key, scalar)
            return self._validated_enum_state(scalar)
        if isinstance(scalar, str) and _is_name_resource(resource.path):
            if is_circuit_name_path(resource.path) and value_config(resource):
                # P06.8: decoded as the coding the gateway reports.
                return coded_display_name(resource)
            return configured_device_name(scalar)
        if isinstance(scalar, (int, float)) and self.options is not None:
            # P84: a number where the reading is one of its texts; Home
            # Assistant refuses a state outside the options with an error.
            return self._validated_enum_state(str(scalar))
        if isinstance(scalar, (int, float)):
            unit, device_class, _, scale = _measurement_attributes(
                resource, description.value_key, icom=self._icom
            )
            if description.native_unit_of_measurement is not None and (
                unit is None
                or _quantity(device_class) != _quantity(description.device_class)
            ):
                return None
            if self._icom and reading_placeholders.outside_icom_range(
                resource.path,
                unit,
                scalar,
                states=reading_placeholders.has_state_list(resource.metadata),
            ):
                return None  # L-28: outside the plausible range of an iCom gateway
            return scalar * scale if scale != 1.0 else scalar
        return scalar

    def _local_state_reading(
        self,
    ) -> tuple[LocalOnlyDefinition, Observation | None] | None:
        """P19-F1: the local definition and the cloud reading of a power
        constraint state; None for every other sensor."""
        if self.entity_description.value_kind != "local_state":
            return None
        found = power_constraint_states.definition(
            self.entity_description.resource_path
        )
        if found is None:
            return None
        return found, power_constraint_states.observation(
            self._snapshot, self.coordinator.gateway.gateway_id
        )

    def _contract_changed(self, kind: str) -> None:
        """Count and log once that a known reading changed its shape (P22)."""
        if self._contract_changes is None:
            self._contract_changes = set()
        elif kind in self._contract_changes:
            return
        self._contract_changes.add(kind)
        self.coordinator.record_contract_change(self.entity_description.resource_path)
        _LOGGER.warning(
            "PointT resource %s changed its %s; the entity shows no value while "
            "this lasts. The value is omitted from logs",
            resource_path_template(self.entity_description.resource_path),
            kind.replace("_", " "),
        )

    def _validated_enum_state(self, value: str) -> str | None:
        """Return only enum states declared by the sensor's current schema."""
        options = self.options
        if options is None or value in options:
            return value

        if self._unknown_enum_values is None:
            self._unknown_enum_values = set()
        if (
            value not in self._unknown_enum_values
            and len(self._unknown_enum_values) < _MAX_TRACKED_UNKNOWN_ENUM_VALUES
        ):
            self._unknown_enum_values.add(value)
            self.coordinator.record_unknown_enum_value(
                self.entity_description.resource_path
            )
        if not self._unknown_enum_warning_logged:
            self._unknown_enum_warning_logged = True
            _LOGGER.warning(
                "Reading %s reported an undeclared enum value; "
                "reporting the entity as unknown. The value is omitted from logs "
                "and counted in diagnostics",
                resource_path_template(self.entity_description.resource_path),
            )
        return None

    @property
    def native_unit_of_measurement(self) -> str | None:
        if self.entity_description.value_kind not in {"value", "nested"}:
            return self.entity_description.native_unit_of_measurement
        snapshot = self._snapshot
        if snapshot is not None:
            unit = _measurement_attributes(
                snapshot.resource, self.entity_description.value_key, icom=self._icom
            )[0]
            self._held_unit = unit
            return unit
        if self._held_unit is not None:
            return self._held_unit
        return self.entity_description.native_unit_of_measurement

    def _boiler_electricity(self, resource: Resource | None = None) -> bool:
        """The total electricity comes directly from the collection's
        ``electricity`` part of a boiler (``burner_share.boiler_electricity``).
        The name follows it when the entity is set up (after a reload)."""
        if resource is None:
            path = self.entity_description.resource_path
            data = getattr(self.coordinator, "data", None) or {}
            resource = (
                data[path].resource
                if path in data
                else (getattr(self.coordinator, "resources", None) or {}).get(path)
            )
        return resource is not None and boiler_electricity(
            self.coordinator, resource.path, _energy_values(resource)
        )

    def _boiler_heat(self) -> bool:
        """X112: the heat of the gateway's collection of total, heating or
        hot water on a hybrid system: the boiler's heat (the heat pump counts
        its own under its heat source). The name follows it when the entity
        is set up (after a reload)."""
        description = self.entity_description
        return (
            description.value_kind == "nested"
            and description.value_key == PRODUCED_PART
            and description.resource_path in _GATEWAY_COLLECTIONS.values()
            and hybrid_plant(self.coordinator)
        )

    def _burner_share(self, resource: Resource) -> bool:
        """The environmental energy of a plant with a burner share is unknown."""
        return burner_reported(_energy_values(resource)) or hybrid_detected(
            self.coordinator
        )

    def _heat_pump_environmental(
        self, resource: Resource
    ) -> tuple[float | None, str] | None:
        """With a burner share: the heat pump's own counters, where it reports
        them (heat minus electricity), instead of the gateway's collection."""
        for mode, path in _GATEWAY_COLLECTIONS.items():
            if path == resource.path:
                return heat_pump_environmental(self.coordinator, mode)
        return None

    def _base_attributes(self) -> Mapping[str, object] | None:
        description = self.entity_description
        if description.value_kind == "environmental_energy":
            snapshot = self._snapshot
            if snapshot is None:
                return None
            burner_share = self._burner_share(snapshot.resource)
            if burner_share or not _electricity_parts(snapshot.resource):
                found = self._heat_pump_environmental(snapshot.resource)
                if found is not None:
                    return {"basis": HEAT_PUMP_COUNTERS}
                if burner_share:
                    return {"reason": BURNER_SHARE}
            return None
        if description.value_kind == "switch_program":
            return self._switch_program_attributes()
        if description.value_kind == "time_of_day":
            snapshot = self._snapshot
            start = (
                None
                if snapshot is None
                else time_of_day.reading_minutes(
                    snapshot.resource.path,
                    snapshot.resource.value,
                    snapshot.resource.metadata.unit,
                )
            )
            return None if start is None else {time_of_day.ATTRIBUTE: start}
        if description.value_kind == "nested" and description.value_key == BURNER_PART:
            # P15.2: the burner's energy is the boiler's.
            return {"heat_generator": HEAT_GENERATOR_BOILER}
        if description.value_kind == "dew_point":
            calculation = self._dew_point_calculation
            if calculation is None:
                return None
            return {
                "source_room_temperature_c": calculation.room_temperature_celsius,
                "source_relative_humidity_percent": (
                    calculation.relative_humidity_percent
                ),
                "calculation_method": "magnus",
                "magnus_a": MAGNUS_A,
                "magnus_b_c": MAGNUS_B_CELSIUS,
            }
        if description.value_kind == "total_electricity":
            snapshot = self._snapshot
            if snapshot is None:
                return None
            values = _energy_values(snapshot.resource)
            if values.get("electricity") is not None:
                if self._boiler_electricity(snapshot.resource):
                    return {
                        "value_source": "direct",
                        "heat_generator": HEAT_GENERATOR_BOILER,
                    }
                return {"value_source": "direct"}
            if values.get("compressor") is not None and compressor_is_electricity(
                snapshot.resource
            ):
                return {"value_source": "calculated", "calculation": "compressor"}
            if (
                values.get("compressor") is not None
                and values.get("eheater") is not None
            ):
                return {
                    "value_source": "calculated",
                    "calculation": "compressor + auxiliary_heater",
                }
            return None
        if (
            description.resource_path == _SYSTEM_PRESSURE_PATH
            and description.value_kind == "value"
        ):
            range_snapshot = self._pressure_range_snapshot
            if range_snapshot is None or not range_snapshot.available:
                return None
            limits = _pressure_limits(range_snapshot.resource)
            return limits.as_attributes() if limits is not None else None
        if description.value_kind != "system_info":
            return None
        snapshot = self._snapshot
        if snapshot is None:
            return None
        attributes: dict[str, object] = {}
        module_number = 0
        for item in snapshot.resource.values:
            if not isinstance(item, dict):
                continue
            module_number += 1
            for source_key, attribute_key in _SYSTEM_INFO_FIELDS.items():
                value = item.get(source_key)
                if isinstance(value, str) and value.strip():
                    attributes[f"modul_{module_number}_{attribute_key}"] = value.strip()
        return attributes or None

    @property
    def extra_state_attributes(self) -> Mapping[str, object] | None:
        attributes = self._base_attributes()
        if self._below_measuring_range():
            attributes = {**(attributes or {}), **below_range_attributes()}
        snapshot = self._snapshot
        if (
            snapshot is not None
            and snapshot.available
            and self._reported_off(snapshot.resource)
        ):
            attributes = {**(attributes or {}), **setpoint_off.off_attributes()}
        if (
            self.entity_description.value_kind == "update_report"
            and snapshot is not None
            and snapshot.available
        ):
            # P19-F4: a bounded summary, never an ID or a log text.
            attributes = {
                **(attributes or {}),
                **system_update.report_attributes(snapshot.resource),
            }
        if (tariff := self._tariff_attributes()) is not None:
            attributes = {**(attributes or {}), **tariff}
        source = shown_source(self.coordinator, self.entity_description, self._snapshot)
        if source is None:
            return attributes
        return {**(attributes or {}), "source": source}

    def _price_resource(self, resource: Resource) -> Resource:
        """F-07: the price list read for today with ``?interval=``, else the
        regular reading."""
        day = self.coordinator.price_day.for_day(dt_util.now().date())
        return day if day is not None else resource

    def _price_part(self, resource: Resource) -> str | float | datetime | None:
        """F-07: one part of the price entry valid now."""
        zone = dt_util.get_default_time_zone()
        items = tariff_prices.entries(self._price_resource(resource))
        entry = tariff_prices.current_entry(items, dt_util.now(), zone)
        key = self.entity_description.value_key or ""
        value = tariff_prices.part_value(entry, key, zone)
        if isinstance(value, str) and self.entity_description.options is not None:
            return self._validated_enum_state(value)
        if isinstance(value, int | float) and not isinstance(value, bool):
            return value
        return value

    def _tariff_attributes(self) -> dict[str, object] | None:
        """F-07: the price list of the day on the price; L-45: whether the
        variable tariff is offered and its entries on the support status."""
        snapshot = self._snapshot
        if snapshot is None or not snapshot.available:
            return None
        description = self.entity_description
        if (
            description.value_kind == "price_info"
            and description.value_key == tariff_prices.PRICE_KEY
        ):
            items = tariff_prices.entries(self._price_resource(snapshot.resource))
            return {
                tariff_prices.DAY_ATTRIBUTE: tariff_prices.day_list(
                    items, dt_util.get_default_time_zone()
                )
            }
        if description.translation_key == "support_status":
            return tariff_prices.support_attributes(snapshot.resource)
        return None

    def _reported_off(self, resource: Resource) -> bool:
        """P10.2: the value equals the reported "off" of its state list, or
        is 0 on a room setpoint of an iCom circuit without the mode "off"."""
        if self.entity_description.value_key is not None:
            return False
        mode = None
        if self._icom and (path := setpoint_off.mode_path(resource.path)):
            snapshot = (self.coordinator.data or {}).get(path)
            mode = snapshot.resource if snapshot is not None else None
        return setpoint_off.reported_off(resource, icom=self._icom, mode=mode)

    def _below_measuring_range(self) -> bool:
        """A4/#73: the cloud reports the declared low-flow value; the reading
        is unknown, and the attribute tells it apart from a missing one."""
        snapshot = self._snapshot
        if snapshot is None or not snapshot.available:
            return False
        value = snapshot.resource.value
        return (
            isinstance(value, int | float)
            and not isinstance(value, bool)
            and value in snapshot.resource.metadata.below_range_values
        )

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        await self._async_start_monotonic_counter()
        await self._async_start_exchange_guard()
        if self.entity_description.value_kind == "switch_program":
            self.async_on_remove(self._cancel_switch_timer)
            self._update_switch_timer()

    async def _async_start_monotonic_counter(self) -> None:
        """An energy total never shows a tiny step below its last number."""
        tolerance = counter_monotonic.tolerance_for(
            self.state_class, self.device_class, self.native_unit_of_measurement
        )
        if tolerance is None or self.unique_id is None:
            return
        store = counter_monotonic.published_counter_store(self.hass)
        await store.async_initialize()
        self._monotonic = counter_monotonic.MonotonicCounter(
            store, self.unique_id, tolerance
        )

    async def _async_start_exchange_guard(self) -> None:
        """P50 (4B): guard a managed counter after a recorded gateway exchange."""
        state_class = self.entity_description.state_class
        source = getattr(self.coordinator, "source", None)
        target_id = getattr(getattr(source, "binding", None), "target_id", None)
        entry = self.coordinator.config_entry
        if (
            state_class not in COUNTER_STATE_CLASSES
            or not isinstance(target_id, str)
            or self.unique_id is None
            or entry is None
        ):
            return
        guard = await async_counter_guard(
            self.hass,
            entry.entry_id,
            target_id,
            self.unique_id,
            state_class,
        )
        self._exchange_guard = guard
        if (exchanged := guard.start()) is None:
            return
        task = self.hass.async_create_background_task(
            self._async_read_recorded_counter(guard, exchanged),
            f"{self.entity_id} recorded counter value",
        )

        def cancel() -> None:
            task.cancel()

        self.async_on_remove(cancel)

    async def _async_read_recorded_counter(
        self, guard: ExchangeCounterGuard, exchanged: datetime
    ) -> None:
        recorded = await exchange_counters.async_last_recorded_value(
            self.hass, self.entity_id, exchanged
        )
        guard.recorded(recorded, self.native_unit_of_measurement, self.device_class)
        self.async_write_ha_state()

    def _local_pass_untouched(self) -> bool:
        """X16: a pass of local readings changed nothing this sensor shows.

        Only plain readings of one resource qualify: no calculation, no second
        resource, no exchange guard, no timer.
        """
        description = self.entity_description
        return (
            description.value_kind in _LOCAL_GATED_KINDS
            and description.secondary_resource_path is None
            and description.resource_path != _SYSTEM_PRESSURE_PATH
            and self._exchange_guard is None
            and untouched(self.coordinator, (description.resource_path,))
        )

    @callback
    def _handle_coordinator_update(self) -> None:
        if self._local_pass_untouched():
            return
        if self.entity_description.value_kind == "switch_program":
            self._update_switch_timer()
        super()._handle_coordinator_update()

    @callback
    def _update_switch_timer(self) -> None:
        """Observe UTC minute boundaries while a valid program is available."""
        snapshot = self._snapshot
        if (
            snapshot is None
            or not self.available
            or not assess_switch_program(snapshot.resource).supported
        ):
            self._cancel_switch_timer()
            return
        self._last_switch_level = self._switch_program_level()
        if self._switch_timer is None:
            # Wall-clock minutes are not elapsed minutes across a DST change.
            # UTC ticks also catch the jump over a missing hour or back into a
            # repeated hour. Only a changed level writes state; no API call runs.
            self._switch_timer = async_track_utc_time_change(
                self.hass, self._handle_switch_minute, second=0
            )

    @callback
    def _handle_switch_minute(self, _now: datetime) -> None:
        if not self.available:
            self._cancel_switch_timer()
            return
        level = self._switch_program_level()
        if level != self._last_switch_level:
            self._last_switch_level = level
            self.async_write_ha_state()

    @callback
    def _cancel_switch_timer(self) -> None:
        if self._switch_timer is not None:
            self._switch_timer()
            self._switch_timer = None
        self._last_switch_level = None

    def _switch_program_level(self) -> str | float | None:
        """Calculate the scheduled level using the gateway's local clock."""
        snapshot = self._snapshot
        if snapshot is None or not snapshot.available:
            return None
        now = self._program_clock()
        level = switch_program_sensor.state(
            assess_switch_program(snapshot.resource),
            self.entity_description.device_class is not SensorDeviceClass.ENUM,
            now.weekday(),
            now.hour * 60 + now.minute,
        )
        if level is None or isinstance(level, float):
            return level
        return self._validated_enum_state(level)

    def _program_clock(self) -> datetime:
        """Now: Home Assistant's clock in the gateway's time zone when reported.

        Else in Home Assistant's time zone. The gateway's own clock is not
        used; its deviation is the separate gateway clock sensor.
        """
        zone = holiday_timezone(
            self.coordinator.resources,
            dt_util.get_default_time_zone(),
            timezones=self.coordinator.holiday_timezones,
        )
        return dt_util.utcnow().astimezone(zone)

    def _switch_program_attributes(self) -> dict[str, object] | None:
        """Expose the weekly switch points and reported limits, never a URI."""
        snapshot = self._snapshot
        if snapshot is None or not snapshot.available:
            return None
        now = self._program_clock()
        # P06.1: the circuit's active program, only from a current reading;
        # a reading whose request got no answer (such as a failed reading
        # after a switch) keeps its last value within its validity.
        active_path = switch_program_sensor.active_path(snapshot.resource.path)
        active = (
            None
            if active_path is None
            else held_snapshot(self.coordinator, active_path)
        )
        return switch_program_sensor.attributes(
            snapshot.resource,
            self.coordinator.switch_program_readings(),
            self.entity_description.device_class is not SensorDeviceClass.ENUM,
            now.weekday(),
            now.hour * 60 + now.minute,
            active=(
                active.resource
                if active is not None
                and active.available
                and active.freshness is Freshness.FRESH
                else None
            ),
        )

    @property
    def device_info(self) -> DeviceInfo:
        return device_info_for_resource(
            self.coordinator, self.entity_description.resource_path
        )

    @property
    def _snapshot(self) -> ResourceSnapshot | None:
        return self._reading(self.entity_description.resource_path)

    @property
    def _icom(self) -> bool:
        """L-28, S-10: the reading comes from an iCom gateway."""
        return is_icom_gateway(getattr(self.coordinator, "gateway", None))

    def _reading(self, path: str) -> ResourceSnapshot | None:
        """Combined sensors never mix in local readings.

        The dew point keeps the stored readings and the strict rule: no input
        whose last request failed. The pressure status is a display value of
        two cloud readings: like any single reading, each keeps its last good
        value within its validity limit when a request gets no answer.
        """
        kind = self.entity_description.value_kind
        if kind == "pressure_status":
            return self.coordinator.displayed_cloud_snapshot(path)
        if kind in _COMBINED_VALUE_KINDS:
            return (self.coordinator.data or {}).get(path)
        return self.coordinator.display_snapshot(path)

    @property
    def _secondary_snapshot(self) -> ResourceSnapshot | None:
        path = self.entity_description.secondary_resource_path
        if path is None:
            return None
        return self._reading(path)

    @property
    def _dew_point_calculation(self) -> DewPointCalculation | None:
        primary = self._snapshot
        secondary = self._secondary_snapshot
        if (
            primary is None
            or not primary.available
            or secondary is None
            or not secondary.available
        ):
            return None
        temperature_unit = TEMPERATURE_UNITS.get(primary.resource.metadata.unit or "")
        temperature = _native_scalar(primary.resource.value)
        if (
            temperature_unit is None
            or secondary.resource.metadata.unit != "%"
            or not isinstance(temperature, int | float)
        ):
            return None
        return calculate_dew_point(
            TemperatureConverter.convert(
                temperature, temperature_unit, UnitOfTemperature.CELSIUS
            ),
            secondary.resource.value,
        )

    @property
    def _pressure_range_snapshot(self) -> ResourceSnapshot | None:
        # Limits are a second reading: the status shows them like its pressure
        # reading, the attributes of the pressure use stored data.
        if self.entity_description.value_kind == "pressure_status":
            return self._reading(_SYSTEM_PRESSURE_RANGE_PATH)
        return (self.coordinator.data or {}).get(_SYSTEM_PRESSURE_RANGE_PATH)


def _nested_scalar_keys(
    value: JsonValue,
    prefix: str = "",
    *,
    include_booleans: bool | None = None,
) -> tuple[str, ...]:
    if not isinstance(value, dict):
        return ()
    keys: list[str] = []
    for key, child in value.items():
        full_key = f"{prefix}.{key}" if prefix else key
        if not _safe_subkey(full_key):
            continue
        if isinstance(child, dict):
            keys.extend(
                _nested_scalar_keys(child, full_key, include_booleans=include_booleans)
            )
        elif not isinstance(child, (list, dict)) and (
            include_booleans is None or isinstance(child, bool) is include_booleans
        ):
            keys.append(full_key)
    return tuple(keys)


def _values_scalar_keys(
    resource: Resource, *, include_booleans: bool | None = None
) -> tuple[str, ...]:
    keys: list[str] = []
    for item in resource.values:
        if not isinstance(item, dict):
            continue
        for key, value in item.items():
            if (
                key not in keys
                and _safe_subkey(key)
                and not isinstance(value, (list, dict))
                and (
                    include_booleans is None
                    or isinstance(value, bool) is include_booleans
                )
            ):
                keys.append(key)
    return tuple(keys)


def _nested_value(resource: Resource, key: str) -> JsonValue:
    value: JsonValue = resource.value
    for part in key.split("."):
        if not isinstance(value, dict) or part not in value:
            value = None
            break
        value = value[part]
    if value is not None:
        return value
    for item in resource.values:
        if isinstance(item, dict) and key in item:
            return item[key]
    return None


def _native_scalar(value: JsonValue) -> str | int | float | None:
    if isinstance(value, (bool, list, dict)):
        return None
    if isinstance(value, float) and (
        not isfinite(value) or value in {32767.0, -32768.0}
    ):
        return None
    return value


def _pressure_number(value: JsonValue) -> float | None:
    """Normalize a finite, non-negative pressure value."""
    if (
        isinstance(value, bool)
        or not isinstance(value, (int, float))
        or not isfinite(value)
        or value < 0
    ):
        return None
    return float(value)


def _pressure_limits(resource: Resource) -> _PressureLimits | None:
    """Return limits when the three lower PointT values are in order.

    S-03 (like the app): the three lower limits are enough for a status
    (critical low, low and normal). The three upper ones count only all
    together: in a plausible order above the lower ones they add the upper
    levels; all three reported out of order give no limits at all.
    """
    lower = tuple(
        _pressure_number(_nested_value(resource, key))
        for key in (
            "lowSystemPressure",
            "shutOfPressureThreshold",
            "lowPressureThreshold",
        )
    )
    upper = tuple(
        _pressure_number(_nested_value(resource, key))
        for key in (
            "highSystemPressure",
            "highPressureThreshold",
            "absoluteHighPressure",
        )
    )
    technical, shutdown, normal_minimum = lower
    if technical is None or shutdown is None or normal_minimum is None:
        return None
    if not technical <= shutdown <= normal_minimum:
        return None
    normal_maximum, upper_limit, absolute = upper
    if normal_maximum is None or upper_limit is None or absolute is None:
        return _PressureLimits(technical, shutdown, normal_minimum)
    if not normal_minimum < normal_maximum <= upper_limit <= absolute:
        return None
    return _PressureLimits(
        technical,
        shutdown,
        normal_minimum,
        normal_maximum,
        upper_limit,
        absolute,
    )


def _pressure_units_agree(pressure: Resource, limits: Resource) -> bool:
    """S-03: False only when the pressure and its limits both report a unit
    and the units differ (any spelling of one unit counts as the same); a
    missing unit is tolerated."""
    units = [
        PRESSURE_UNITS.get(unit) or unit.strip().casefold()
        for unit in (pressure.metadata.unit, limits.metadata.unit)
        if unit and unit.strip()
    ]
    return len(units) < 2 or units[0] == units[1]


def _pressure_status(pressure: float, limits: _PressureLimits) -> str:
    """Classify current pressure while giving safety limits precedence.

    S-03: "low" up to and including the lower normal limit, like the app; a
    pressure below the technical minimum stays "critical_low"."""
    if pressure <= limits.shutdown_pressure:
        return "critical_low"
    if pressure <= limits.normal_minimum:
        return "low"
    if limits.normal_maximum is None or limits.upper_pressure_limit is None:
        return "normal"
    if pressure < limits.normal_maximum:
        return "normal"
    if pressure < limits.upper_pressure_limit:
        return "high"
    return "critical_high"


def _system_info_summary(resource: Resource) -> str:
    """Build a bounded human-readable module summary for the sensor state."""
    modules: list[str] = []
    for number, item in enumerate(
        (value for value in resource.values if isinstance(value, dict)), start=1
    ):
        label = _first_nonempty_string(item, _SYSTEM_INFO_LABEL_FIELDS)
        version = _first_nonempty_string(item, _SYSTEM_INFO_VERSION_FIELDS)
        module = label or f"Modul {number}"
        if version and version != label:
            module = f"{module} · Version {version}"
        modules.append(module)
    if not modules:
        return "Keine Module erkannt"

    for included in range(len(modules), 0, -1):
        omitted = len(modules) - included
        suffix = f"; … (+{omitted} weitere)" if omitted else ""
        summary = "; ".join(modules[:included]) + suffix
        if len(summary) <= _MAX_SENSOR_STATE_LENGTH:
            return summary
    return f"{modules[0][: _MAX_SENSOR_STATE_LENGTH - 1]}…"


def _first_nonempty_string(
    item: Mapping[str, JsonValue], fields: tuple[str, ...]
) -> str | None:
    for field in fields:
        value = item.get(field)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return None


def _is_boolean_resource(resource: Resource) -> bool:
    if is_dhw_safety_path(resource.path):
        return True
    if legacy_bus.EXTRA_DHW_ACTIVE.fullmatch(resource.path):
        return True  # P17b: "ON"/"OFF" text, a binary sensor
    if (softener := softener_capability(resource.path)) is not None:
        return softener.kind == "binary"
    return (
        isinstance(resource.value, bool)
        or resource.metadata.resource_type == "booleanValue"
    )


def _energy_values(resource: Resource) -> dict[str, float]:
    return {
        key: reading.value
        for key, reading in assess_energy(resource).readings
        if reading.value is not None
    }


def _electricity_parts(resource: Resource) -> bool:
    """The collection reports the compressor and the heater part, valid or
    not: its environmental energy is its own (X112). The same rule decides
    whether the heat pump's own counters are read (``counter_reads``)."""
    return reports_electricity_parts(resource)


def _quantity(device_class: SensorDeviceClass | None) -> SensorDeviceClass | None:
    """The quantity a later reading must keep; both temperature classes are one.

    A temperature or a temperature difference is decided when the entity is
    created (HAQ-4: kelvin means a difference); a later reading in another
    temperature unit keeps that meaning and is shown in its reported unit.
    """
    if device_class is SensorDeviceClass.TEMPERATURE_DELTA:
        return SensorDeviceClass.TEMPERATURE
    return device_class


def _measurement_attributes(
    resource: Resource, value_key: str | None, *, icom: bool = False
) -> tuple[str | None, SensorDeviceClass | None, SensorStateClass | None, float]:
    path = resource.path
    unit = implied_unit(path, resource.metadata.unit, icom=icom)
    if is_operation_setpoints(path):
        # F-05: degrees Celsius per use, a setting without statistics.
        return UnitOfTemperature.CELSIUS, SensorDeviceClass.TEMPERATURE, None, 1.0
    if (softener := softener_capability(path)) is not None:
        unit = softener_unit(resource)
        if softener.suffix == "sensor/availableWater" and unit is not None:
            return (
                UnitOfVolume.CUBIC_METERS
                if unit in {"m3", "m³"}
                else UnitOfVolume.LITERS,
                SensorDeviceClass.VOLUME_STORAGE,
                SensorStateClass.MEASUREMENT,
                1.0,
            )
    if is_energy_collection(resource):
        return (
            UnitOfEnergy.KILO_WATT_HOUR,
            SensorDeviceClass.ENERGY,
            SensorStateClass.TOTAL_INCREASING,
            1.0,
        )
    if is_runtime_path(path):
        return (
            UnitOfTime.HOURS,
            SensorDeviceClass.DURATION,
            SensorStateClass.TOTAL_INCREASING,
            assess_runtime(resource).scale or 1.0,
        )
    if path.endswith("/numberOfStarts"):
        return None, None, SensorStateClass.TOTAL_INCREASING, 1.0
    if (temperature_unit := TEMPERATURE_UNITS.get(unit or "")) is not None:
        return (
            temperature_unit,
            # HAQ-4: a kelvin value is a difference (a hysteresis or spread),
            # as on the local side; as a temperature Home Assistant would
            # convert 5 K to -268.15 °C.
            SensorDeviceClass.TEMPERATURE_DELTA
            if temperature_unit == "K"
            or re.fullmatch(
                r"/system/variableTariff/(?:ch|dhw)/(?:highPriceDelta|lowPriceDelta)",
                path,
            )
            else SensorDeviceClass.TEMPERATURE,
            SensorStateClass.MEASUREMENT,
            1.0,
        )
    # X91: a pressure unit in any letter case ("Bar").
    if (pressure := PRESSURE_UNITS.get(unit or "")) is not None:
        pressure_unit = {
            "bar": UnitOfPressure.BAR,
            "mbar": UnitOfPressure.MBAR,
            "hPa": UnitOfPressure.HPA,
            "kPa": UnitOfPressure.KPA,
            "Pa": UnitOfPressure.PA,
        }[pressure]
        return (
            pressure_unit,
            SensorDeviceClass.PRESSURE,
            SensorStateClass.MEASUREMENT,
            1.0,
        )
    if POWER_UNITS.get(unit or "") == "W":
        return (
            UnitOfPower.WATT,
            SensorDeviceClass.POWER,
            SensorStateClass.MEASUREMENT,
            1.0,
        )
    if POWER_UNITS.get(unit or "") == "kW":
        return (
            UnitOfPower.KILO_WATT,
            SensorDeviceClass.POWER,
            SensorStateClass.MEASUREMENT,
            1.0,
        )
    if (energy_unit := ENERGY_UNITS.get(unit or "")) is not None:
        return (
            energy_unit[0],
            SensorDeviceClass.ENERGY,
            (
                # P69: a recording set by hand on the gateway, no growing
                # total; an energy is never a measurement. P98: so are the
                # tank levels of the energy monitoring.
                None
                if path.startswith(ENERGY_MONITORING_DIRECTORY)
                else SensorStateClass.TOTAL_INCREASING
                if path.endswith(("Consumption", "/solarYield"))
                else SensorStateClass.MEASUREMENT
            ),
            energy_unit[1],
        )
    if path == FAN_SPEED_SETPOINT_PATH and unit in _SPEED_UNITS:
        # P69: a fan speed setpoint of an iCom gateway, in revolutions.
        return REVOLUTIONS_PER_MINUTE, None, SensorStateClass.MEASUREMENT, 1.0
    if unit in {"l", "L"}:
        return (
            UnitOfVolume.LITERS,
            SensorDeviceClass.WATER,
            (
                SensorStateClass.TOTAL_INCREASING
                if path.endswith("TotalConsumption")
                else SensorStateClass.MEASUREMENT
            ),
            1.0,
        )
    if unit in {"m3", "m³"}:
        device_class = (
            SensorDeviceClass.GAS
            if "gas" in path.casefold()
            else SensorDeviceClass.WATER
        )
        return (
            UnitOfVolume.CUBIC_METERS,
            device_class,
            SensorStateClass.TOTAL_INCREASING,
            1.0,
        )
    if unit in _AIR_FLOW_UNITS and _VENTILATION_LEVEL.fullmatch(path):
        return (
            UnitOfVolumeFlowRate.CUBIC_METERS_PER_HOUR,
            SensorDeviceClass.VOLUME_FLOW_RATE,
            None,
            1.0,
        )
    if unit in {"l/min", "L/min"}:
        return (
            UnitOfVolumeFlowRate.LITERS_PER_MINUTE,
            SensorDeviceClass.VOLUME_FLOW_RATE,
            SensorStateClass.MEASUREMENT,
            1.0,
        )
    if path == WIFI_SIGNAL_PATH and unit in SIGNAL_UNITS:
        # R-39: the Wi-Fi signal of a gateway, in the unit it reports.
        return (
            unit,
            SensorDeviceClass.SIGNAL_STRENGTH,
            SensorStateClass.MEASUREMENT,
            1.0,
        )
    if unit == TEMPERATURE_GRADIENT_UNIT:
        # G3: the temperature gradient of a radiator valve; no device class
        # of Home Assistant has this unit, so it is shown as sent.
        return TEMPERATURE_GRADIENT_UNIT, None, SensorStateClass.MEASUREMENT, 1.0
    if (duration_unit := DURATION_UNITS.get(unit or "")) is not None:
        return (
            duration_unit,
            SensorDeviceClass.DURATION,
            SensorStateClass.MEASUREMENT,
            1.0,
        )
    if unit == "%":
        percentage_device_class = next(
            (
                candidate
                for pattern, candidate in _PERCENTAGE_DEVICE_CLASS_PATTERNS
                if pattern.fullmatch(path)
            ),
            None,
        )
        return (
            PERCENTAGE,
            percentage_device_class,
            SensorStateClass.MEASUREMENT,
            1.0,
        )
    if value_key in {"percent", "cur_percent"}:
        return PERCENTAGE, None, SensorStateClass.MEASUREMENT, 1.0
    if resource.metadata.resource_type == "floatValue":
        return None, None, SensorStateClass.MEASUREMENT, 1.0
    return None, None, None, 1.0


def _enum_translation_key(resource: Resource, value_key: str | None) -> str | None:
    """Return the state-translation group for a known textual PointT value."""
    if rrc.scalar_field(resource.path) == "userMode":
        return "rrc_user_mode"
    if is_additional_app_scalar(resource.path) and resource.path.endswith(
        "/operationMode"
    ):
        return "heating_circuit_operation_mode"
    if (
        softener := softener_capability(resource.path)
    ) is not None and softener.kind == "phase":
        return "softener_regeneration_phase"
    if (
        resource.path in ("/gateway/update/status", system_update.STATUS_PATH)
        and value_key == "status.value"
    ):
        return "update_status"
    if (
        resource.path == "/system/variableTariff/supportStatus"
        and value_key == "values"
    ):
        return "support_status"
    if resource.path == "/heatSources/actualHeatDemand" and value_key == "values":
        return None if _heat_demand_is_number(resource) else "heat_demand"
    if value_key is not None or not isinstance(resource.value, str):
        return None
    path = resource.path
    tail = path.rsplit("/", 1)[-1]
    if path.startswith("/heatingCircuits/"):
        if re.fullmatch(r"/heatingCircuits/[^/]+/cooling/controlType", path):
            return "heating_circuit_cooling_control_type"
        return {
            "switchProgramMode": "heating_circuit_switch_program_mode",
            "operationMode": "heating_circuit_operation_mode",
            "overallStatus": "heating_circuit_overall_status",
            "currentSuWiMode": "heating_circuit_summer_winter_mode",
            "suWiSwitchMode": "heating_circuit_summer_winter_switch_mode",
            "heatCoolMode": "heating_circuit_heat_cool_mode",
            "heatingType": "heating_circuit_type",
            "controlType": "heating_circuit_control_type",
        }.get(tail)
    if path.startswith("/dhwCircuits/"):
        return {
            "currentTemperatureLevel": "hot_water_temperature_level",
            "operationMode": "hot_water_operation_mode",
            "overallStatus": "hot_water_overall_status",
            "charge": "on_off_state",
            "reduceTempOnAlarm": "on_off_state",
            "tdMode": "on_off_state",
            "tdweekDay": "thermal_disinfection_weekday",  # G1
        }.get(tail)
    if tail == "heatPumpType":
        return "heat_pump_type"
    if path == "/heatSources/type" or re.fullmatch(r"/heatSources/hs[^/]+/type", path):
        return "heat_source_type"
    if re.fullmatch(r"/heatSources/hs[^/]+/defrostActive", path):
        return "on_off_state"
    if re.fullmatch(r"/heatSources/hs[^/]+/refrigerant/status", path):
        return "refrigerant_status"  # G1: as the same local reading
    if re.fullmatch(r"/ventilation/zone[^/]+/exhaustFanLevel", path):
        return "ventilation_fan_level"
    if re.fullmatch(
        r"(?:/heatingCircuits/[^/]+/(?:boostMode|openWindowDetection/(?:enabled|status)|setpointOptimization)|/dhwCircuits/[^/]+/recirculation/enabled|/heatSources/hybrid/(?:reminderEnable|reminderLapsed)|/system/(?:appliance/enabled|powerGuard/active|powerLimitation/active|silentMode/enabled|variableTariff/(?:ch|dhw)/(?:highPriceEnable|lowPriceEnable|optimization))|/solarCircuits/[^/]+/maxTemperatureReached|/pool/enabled|/zones/zone[^/]+/childLock|/pv/(?:enable|surplusAvailable))",
        path,
    ):
        return "on_off_state"
    return {
        "/gateway/dataProcessing/status": "data_processing_status",
        "/system/type": "system_type",
        "/system/awayMode/enabled": "on_off_state",
        "/system/globalSeasonOptimizer/currentMode": "season_optimizer_mode",
        "/system/iSRC/supportStatus": "isrc_support_status",
        "/system/iSRC/installationStatus": "isrc_installation_status",
        # The read-only form of the season switching (system mode).
        "/system/seasonOptimizer/mode": "season_optimizer_mode",
        "/heatSources/chStatus": "on_off_state",
        "/heatSources/compressor/status": "compressor_status",
        "/heatSources/Source/eHeater/status": "electric_auxiliary_heater_status",
        "/heatSources/additionalHeater/operationMode": (
            "auxiliary_heater_operation_mode"
        ),
        "/heatSources/additionalHeater/primary/status": (
            "electric_auxiliary_heater_status"
        ),
        "/heatSources/currentEmergencyMode": "on_off_state",
        "/heatSources/emStatus": "energy_management_status",
        "/heatSources/flameStatus": "on_off_state",
        hybrid_controls.STRATEGY_PATH: hybrid_controls.TRANSLATION_KEY,
        "/heatSources/pvContactState": "pv_contact_state",
        "/heatSources/smartFunction/active": "on_off_state",
        "/heatSources/smartFunction/enabled": "on_off_state",
        "/heatSources/standbyMode": "on_off_state",
        "/system/sensors/temperatures/outdoorTemperatureSource": (
            "outdoor_temperature_source"
        ),
        "/system/variableTariff/supportStatus": "support_status",
        "/heatSources/hybrid/activeHeatSource": "hybrid_active_heat_source",
        "/system/lowNoise/mode": "low_noise_mode",
    }.get(path)


def _known_value_keys(path: str) -> tuple[str, ...]:
    """Return stable subkeys for resources whose startup payload may be partial."""
    if path == _SYSTEM_PRESSURE_RANGE_PATH:
        return _SYSTEM_PRESSURE_RANGE_KEYS
    if re.fullmatch(r"/heatSources/[^/]+/numberOfStarts", path):
        return (*_KNOWN_MULTIPART_KEYS, "pool")
    if re.fullmatch(r"/heatSources/[^/]+/workingTime", path):
        return _KNOWN_MULTIPART_KEYS
    return ()


_HEAT_DEMAND_PARTS = ("ch", "dhw", "frost")
_HEAT_DEMAND_ALIASES = {
    "central_heating": "ch",
    "heating": "ch",
    "ch_heat": "ch",
    "domestic_hot_water": "dhw",
    "hot_water": "dhw",
    "dhw_exclusive": "dhw",
    "dhw_nonexclusive": "dhw",
    "frost_protection": "frost",
}


def _heat_demand_is_number(resource: Resource) -> bool:
    """The heat demand reported as one number (for example a percentage)
    instead of a list of demands."""
    return (
        not resource.has_values
        and isinstance(resource.value, int | float)
        and not isinstance(resource.value, bool)
    )


def _heat_demand_state(resource: Resource) -> str:
    """Combine the active PointT demand list into one stable enum state.

    ``ch_heat`` is a heating demand, ``dhw_exclusive`` and
    ``dhw_nonexclusive`` are hot water demands. An entry without a state of
    its own (``ch_cool``, ``pool`` or a new one) keeps its spelling: alone
    it shows as reported when the device declares it, otherwise the state is
    unknown. Only an empty list or empty entries mean no demand.
    """
    active: set[str] = set()
    for item in resource.values:
        if not isinstance(item, str):
            continue
        normalized = re.sub(r"[^a-z0-9]+", "_", item.casefold()).strip("_")
        if normalized:
            active.add(_HEAT_DEMAND_ALIASES.get(normalized, normalized))
    ordered = [item for item in _HEAT_DEMAND_PARTS if item in active]
    ordered.extend(sorted(active.difference(_HEAT_DEMAND_PARTS)))
    return "_".join(ordered) if ordered else "none"


def _enum_options(resource: Resource, translation_key: str) -> list[str]:
    """Combine known, advertised, and current values into valid enum options.

    An empty text is no option: a device that lists ``""`` among its values
    (as the heat demand may) offers nothing with it (X44).
    """
    if translation_key == "softener_regeneration_phase":
        return list(PHASES)
    options = list(_ENUM_OPTIONS[translation_key])
    for candidate in (
        *resource.metadata.allowed_values,
        *resource.values,
        resource.value,
    ):
        if isinstance(candidate, str) and candidate.strip():
            normalized = _enum_state(translation_key, candidate)
            if normalized not in options:
                options.append(normalized)
    return options


def _enum_state(translation_key: str, value: str) -> str:
    """O107: a device spelling as the known option it denotes, if any.

    Only for the decided readings (iSRC installation and support status,
    season switching): ``TIMEOUT``, ``SUPPORTED`` or ``forcedHeat`` show
    their translated state. Every other enum keeps its earlier states.
    """
    translated = enum_value_to_ha(translation_key, value)
    if translation_key not in _NORMALIZED_ENUM_KEYS:
        return translated
    known = _ENUM_OPTIONS.get(translation_key, ())
    if translated in known:
        return translated
    normalized = _CAMEL_BOUNDARY.sub("_", translated).casefold()
    return normalized if normalized in known else translated


def _semantic_key(path: str, subkey: str | None) -> str:
    normalized = path.strip("/").replace("/", ":")
    return f"{normalized}:{subkey}" if subkey else normalized


_PRIMARY_PATHS = frozenset(
    {
        "/system/awayMode/enabled",
        "/system/sensors/temperatures/outdoor_t1",
    }
)

_DIAGNOSTIC_TAILS = frozenset(
    {"numberOfStarts", "supplyFlowCondenserTemp", "workingTime"}
)


def _entity_category(resource: Resource) -> EntityCategory | None:
    """Classify operating values, settings, and service diagnostics."""
    path = resource.path
    tail = path.rsplit("/", 1)[-1]
    if "/emon/" in path:
        return None
    if is_read_only_control_mirror(path):
        return EntityCategory.DIAGNOSTIC
    if (named := cloud_named_reading(path)) is not None and named.enabled:
        return None  # RV095 m17: TC1 like the same local reading
    if path in legacy_bus.PRIMARY_READINGS:
        return None  # P17b: a CAN system's outdoor temperature and compressor
    if capability_maturity(path) is CapabilityMaturity.UNDERSTOOD:
        return EntityCategory.DIAGNOSTIC
    if path in _PRIMARY_PATHS:
        return None
    if path == "/heatSources/systemPressureRange" or tail in _DIAGNOSTIC_TAILS:
        return EntityCategory.DIAGNOSTIC
    if poll_group(resource) is PollGroup.STATIC or path.startswith(
        ("/gateway/", "/system/")
    ):
        return EntityCategory.DIAGNOSTIC
    return None


def _is_name_resource(path: str) -> bool:
    """Return whether a PointT string contains a user-facing configured name."""
    tail = path.rsplit("/", 1)[-1]
    return tail == "name" or bool(re.fullmatch(r"name[A-Z0-9]+", tail))


def _safe_subkey(key: str) -> bool:
    normalized = key.lower().replace("_", "")
    return not any(token in normalized for token in _UNSAFE_SUBKEY_TOKENS)


def _total_electricity_name(path: str) -> str:
    return resource_name(path, "electricity")


class BoschBuderusSourceSensor(BoschBuderusSensor):
    """One source of a paired reading alone, for troubleshooting (P18).

    Disabled by default and without long-term statistics, so it never adds a
    second statistic or energy series next to the regular sensor.
    """

    def __init__(
        self,
        coordinator: BoschBuderusDataUpdateCoordinator,
        description: BoschBuderusSensorEntityDescription,
        source: str,
    ) -> None:
        super().__init__(
            coordinator,
            replace(
                description,
                state_class=None,
                entity_category=EntityCategory.DIAGNOSTIC,
                entity_registry_enabled_default=False,
            ),
        )
        self.source = source
        self._attr_unique_id = f"{self._attr_unique_id}:source_{source}"
        self._attr_name = (
            f"{self._attr_name} ({source_suffix(coordinator.hass, source)})"
        )

    @property
    def extra_state_attributes(self) -> Mapping[str, object] | None:
        return self._base_attributes()

    def _reading(self, path: str) -> ResourceSnapshot | None:
        return self.coordinator.source_snapshot(path, self.source)

    def _validated_enum_state(self, value: str) -> str | None:
        # A local state outside the cloud's declared options is unknown here,
        # without counting it as an undeclared PointT value.
        options = self.options
        return value if options is None or value in options else None
