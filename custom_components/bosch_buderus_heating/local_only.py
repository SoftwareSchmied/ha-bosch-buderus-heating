"""Readings only the local access provides, as their own entities (P45).

The cloud does not offer these readings on every plant; the local access
reads them anyway with its polling plan. They become entities only for paths
the local access of this plant could actually read, and only when no cloud
resource of the same path exists (that one keeps its own entity). Without a
current local reading the entity is unavailable: there is no cloud value to
fall back to. Device states such as an open sensor are shown as unknown, never
as a number.

Reviewed readings have a fixed meaning, unit and default activation. The
controller's internal signals and the external inputs are offered generically
and disabled, only with numeric readings: their unit comes from the reading,
they get no statistics, and identifiers are never offered.
"""

from __future__ import annotations

import json
import math
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, replace
from decimal import Decimal
from functools import lru_cache
from pathlib import Path
from types import MappingProxyType
from typing import Any, Final

from homeassistant.components.sensor import SensorDeviceClass, SensorStateClass
from homeassistant.const import (
    PERCENTAGE,
    UnitOfPower,
    UnitOfPressure,
    UnitOfTemperature,
    UnitOfTime,
    UnitOfVolumeFlowRate,
)

from .i18n import language_code, localize
from .observations import ERROR_MARKERS, Observation, ValueStatus, canonical_unit
from .plant_detection import outdoor_unit_disconnected

TEMPERATURE = "temperature"
POWER = "power"
FLOW = "flow"
PERCENT = "percent"
HUMIDITY = "humidity"
ROTATION = "rotation"
CONCENTRATION = "concentration"
DURATION = "duration"
# G2: a pressure (bar and the other pressure spellings).
PRESSURE = "pressure"
# G2 (decision 3 B): free text, shown as reported.
TEXT = "text"
# A reviewed name whose unit is not established: no device class, no statistics.
READING = "reading"
STATE = "state"
# C10-b: an on/off state reported as true/false, 1/0 or on/off.
FLAG = "flag"
# C10-b: the smart grid mode, a number or a declared state.
MODE = "mode"
GENERIC = "generic"
# Kinds shown as an enum sensor.
ENUM_KINDS = frozenset({STATE, FLAG, MODE})

# Canonical local unit -> Home Assistant unit and device class.
_UNITS: dict[str, tuple[str, SensorDeviceClass | None]] = {
    "°C": (UnitOfTemperature.CELSIUS, SensorDeviceClass.TEMPERATURE),
    "K": (UnitOfTemperature.KELVIN, SensorDeviceClass.TEMPERATURE),
    "W": (UnitOfPower.WATT, SensorDeviceClass.POWER),
    "kW": (UnitOfPower.KILO_WATT, SensorDeviceClass.POWER),
    "l/h": (UnitOfVolumeFlowRate.LITERS_PER_HOUR, SensorDeviceClass.VOLUME_FLOW_RATE),
    "l/min": (
        UnitOfVolumeFlowRate.LITERS_PER_MINUTE,
        SensorDeviceClass.VOLUME_FLOW_RATE,
    ),
    "%": (PERCENTAGE, None),
    "bar": (UnitOfPressure.BAR, SensorDeviceClass.PRESSURE),
    # Pressure spellings of generic signals: the unit is recognized as
    # reported, the value is never converted.
    "mbar": (UnitOfPressure.MBAR, SensorDeviceClass.PRESSURE),
    "hPa": (UnitOfPressure.HPA, SensorDeviceClass.PRESSURE),
    "kPa": (UnitOfPressure.KPA, SensorDeviceClass.PRESSURE),
    "Pa": (UnitOfPressure.PA, SensorDeviceClass.PRESSURE),
    "s": (UnitOfTime.SECONDS, SensorDeviceClass.DURATION),
    "min": (UnitOfTime.MINUTES, SensorDeviceClass.DURATION),
    "h": (UnitOfTime.HOURS, SensorDeviceClass.DURATION),
    "1/min": ("rpm", None),
    "rpm": ("rpm", None),
    "ppm": ("ppm", None),
}
_KIND_CLASSES = {
    TEMPERATURE: SensorDeviceClass.TEMPERATURE,
    POWER: SensorDeviceClass.POWER,
    FLOW: SensorDeviceClass.VOLUME_FLOW_RATE,
    DURATION: SensorDeviceClass.DURATION,
    PRESSURE: SensorDeviceClass.PRESSURE,
}
# Error markers of temperature readings, also in their one-decimal form.
# C5: bounds for states a device declares in addition to the reviewed ones.
MAX_STATES = 64
_MAX_STATES = MAX_STATES
_MAX_STATE_LENGTH = 64
_TEMPERATURE_MARKERS = frozenset(
    Decimal(marker) for marker in ("32767", "-32768", "3276.7", "-3276.8")
)
# The "invalid" markers v16 declares for the humidity and the air quality of
# a ventilation unit; a reading of an older firmware may send them without
# declaring them. Neither is a possible value (above 100 % or the sensor range).
_UNDECLARED_MARKERS: Mapping[str, frozenset[Decimal]] = MappingProxyType(
    {
        TEMPERATURE: _TEMPERATURE_MARKERS,
        HUMIDITY: frozenset({Decimal(255)}),
        CONCENTRATION: frozenset({Decimal(65535)}),
    }
)
# Kinds whose documented unit has no device class of its own.
_KIND_UNITS = {ROTATION: "rpm", CONCENTRATION: "ppm"}
# Identifiers, addresses and secrets of the controller or its links: never
# offered, whatever their value looks like.


@dataclass(frozen=True, slots=True)
class LocalOnlyDefinition:
    pattern: re.Pattern[str]
    key: str
    kind: str
    enabled: bool
    # German, English; ``{}`` is filled from the path. Other languages are
    # looked up by the English name in ``i18n``.
    names: tuple[str, str]
    translation_key: str | None = None
    options: tuple[str, ...] = ()
    # C10-b: the unit used only while a reading declares none.
    default_unit: str | None = None
    # C10-b: the on/off form of a signal that may also be a temperature.
    alternate: LocalOnlyDefinition | None = None
    # C10-b: meaning not verified on a real system.
    unverified: bool = False
    # C7-4: the unit Home Assistant shows for a new entity (for example a
    # run time reported in seconds shown in hours).
    suggested_unit: str | None = None
    # A run time that only grows (long-term statistics as a counter).
    counter: bool = False
    # Declared states of an on/off signal that mean "on" (besides the
    # usual true/on/1), for example the hot water heat-up phases.
    on_states: frozenset[str] = frozenset()
    # A generic signal that is an on/off state whatever form its answer
    # takes: never a number, a unit or a temperature.
    flag_only: bool = False
    # A state outside the reviewed and the declared ones is shown as
    # reported (an option of its own); camel case words are joined with
    # "_", as in the reviewed states.
    reported_states: bool = False
    # P16e: the resource path whose group names the entity, for the signals
    # of heating circuit 1 the circuit ("Heating circuit 1 \N{EN DASH} Supply
    # setpoint (signal)", like the circuit's other entities). G2: with "{}"
    # for the number of a numbered circuit or heat pump (``group_path_for``).
    group_path: str | None = None
    # G2: a diagnostic entity whatever form its answer gives it.
    diagnostic_entity: bool = False
    # G2 (m18): a documented reading named after 0.9.4 whose unit no answer
    # has shown yet. Like its generic form before, a reading without a unit,
    # with an unknown unit or with a unit of another quantity still shows its
    # number (without a device class); only a fitting unit gives the class.
    tolerant_unit: bool = False


def _define(
    pattern: str,
    key: str,
    kind: str,
    names: tuple[str, str],
    *,
    enabled: bool = False,
    translation_key: str | None = None,
    options: tuple[str, ...] = (),
    counter: bool = False,
    flag_only: bool = False,
    reported_states: bool = False,
    diagnostic_entity: bool = False,
    tolerant_unit: bool = False,
) -> LocalOnlyDefinition:
    return LocalOnlyDefinition(
        re.compile(pattern),
        key,
        kind,
        enabled,
        names,
        translation_key,
        options,
        counter=counter,
        flag_only=flag_only,
        reported_states=reported_states,
        diagnostic_entity=diagnostic_entity,
        tolerant_unit=tolerant_unit,
    )


_FLAG_OPTIONS = ("on", "off")
POWER_CONSTRAINT_STATES = ("power_elec_limitation", "power_guard", "power_peak_shaving")
SMART_GRID_MODES = ("blocked", "normal", "preferred", "forced")
_SMART_GRID_OPTIONS = (*SMART_GRID_MODES, "not_used")
# LOE-3: the numbers of a smart grid mode without a state map, as the
# controller declares them with one (Not_used 0, EVU_block_active 1,
# Normal_operation 2, Smart_grid 3, Force_smart_grid 4). Not verified: no
# answer without a state map has been seen, on a controller or on an HM200.
_SMART_GRID_NUMBERS = ("not_used", *SMART_GRID_MODES)
# Declared state names of the smart grid mode and their SG-Ready meaning.
_SMART_GRID_NAMES = {
    "evu_block_active": "blocked",
    "blocked": "blocked",
    "normal_operation": "normal",
    "normal": "normal",
    "smart_grid": "preferred",
    "preferred": "preferred",
    "force_smart_grid": "forced",
    "forced": "forced",
    "not_used": "not_used",
}


def _hybrid(
    signal: str,
    key: str,
    kind: str,
    names: tuple[str, str],
    unit: str | None = None,
    *,
    flag: tuple[str, str] | None = None,
    counter: bool = False,
) -> LocalOnlyDefinition:
    """C10-b: one signal of a hybrid manager (HM200), disabled by default."""
    path = re.escape("/signals/HYBMAN." + signal)
    alternate = (
        LocalOnlyDefinition(
            re.compile(path),
            key + "_active",
            FLAG,
            False,
            flag,
            "on_off_state",
            _FLAG_OPTIONS,
            unverified=True,
        )
        if flag is not None
        else None
    )
    options = (
        _FLAG_OPTIONS if kind == FLAG else _SMART_GRID_OPTIONS if kind == MODE else ()
    )
    translation_key = (
        "on_off_state" if kind == FLAG else "smart_grid_mode" if kind == MODE else None
    )
    return LocalOnlyDefinition(
        re.compile(path),
        key,
        kind,
        False,
        names,
        translation_key,
        options,
        default_unit=unit,
        alternate=alternate,
        unverified=True,
        counter=counter,
    )


def _signal(
    signal: str,
    key: str,
    kind: str,
    names: tuple[str, str],
    *,
    enabled: bool = False,
    translation_key: str | None = None,
    options: tuple[str, ...] = (),
    suggested_unit: str | None = None,
    default_unit: str | None = None,
    counter: bool = False,
    on_states: frozenset[str] = frozenset(),
    flag_only: bool = False,
    group_path: str | None = None,
) -> LocalOnlyDefinition:
    """C7: one controller signal with a reviewed meaning."""
    if kind == FLAG:
        translation_key, options = translation_key or "on_off_state", _FLAG_OPTIONS
    if kind == MODE:
        translation_key, options = "smart_grid_mode", _SMART_GRID_OPTIONS
    return LocalOnlyDefinition(
        re.compile(re.escape("/signals/" + signal)),
        key,
        kind,
        enabled,
        names,
        translation_key,
        options,
        suggested_unit=suggested_unit,
        default_unit=default_unit,
        counter=counter,
        on_states=on_states,
        flag_only=flag_only,
        group_path=group_path,
    )


_HP1 = "SRC.CUHP.HP1."
# P16e: the signals of heating circuit 1 are named in its group.
_CIRCUIT_1 = "/heatingCircuits/hc1"
CONTROLLER_SIGNALS: tuple[LocalOnlyDefinition, ...] = (
    # C7-1: on/off states reported as true/false.
    _signal(
        "SRC.CUHP.HMI.CompressorActive",
        "compressor_active",
        FLAG,
        ("Kompressor läuft (Anzeigesignal)", "Compressor running (display signal)"),
        enabled=True,
    ),
    _signal(
        _HP1 + "CompressorStatus",
        "compressor_status",
        FLAG,
        (
            "Kompressor läuft (Wärmepumpensignal)",
            "Compressor running (heat pump signal)",
        ),
    ),
    _signal(
        _HP1 + "DHWValve",
        "dhw_valve",
        FLAG,
        ("3-Wege-Ventil Warmwasser (VW1)", "Hot water 3-way valve (VW1)"),
        enabled=True,
        translation_key="dhw_valve_position",
    ),
    # The hot water heat-up as on/off; the controller declares FALSE,
    # HEAT and POSTHEAT. On the reference heat pump HEAT matched every hot
    # water charge (the 3-way valve VW1 at hot water, the 4-way valve VR4 at
    # heating); POSTHEAT was not seen and counts as heating up as well.
    # Disabled: VW1 and the refrigerant circuit status show it already.
    _signal(
        "SRC.IntDHW.HeatUpActive",
        "hot_water_heat_up",
        FLAG,
        ("Warmwasserbereitung aktiv", "Hot water heat-up active"),
        on_states=frozenset({"heat", "postheat"}),
    ),
    _signal(
        _HP1 + "FourwayValve",
        "four_way_valve",
        FLAG,
        ("4-Wege-Ventil (VR4)", "4-way valve (VR4)"),
        enabled=True,
        translation_key="four_way_valve_position",
    ),
    *(
        _signal(
            _HP1 + f"ElectricalHeaterStep{step}",
            f"electric_heater_step_{step}",
            FLAG,
            (f"Zuheizer Stufe {step}", f"Auxiliary heater stage {step}"),
            enabled=step <= 3,
        )
        for step in (1, 2, 3, 4)
    ),
    _signal(
        _HP1 + "DripPanHeater",
        "drip_pan_heater",
        FLAG,
        ("Kondensatwannenheizung (EA0)", "Drip pan heater (EA0)"),
        enabled=True,
    ),
    _signal(
        _HP1 + "CrankcaseHeater",
        "crankcase_heater",
        FLAG,
        ("Kurbelwannenheizung", "Crankcase heater"),
        enabled=True,
    ),
    _signal(
        _HP1 + "CHPumpRelay",
        "heating_pump_relay",
        FLAG,
        ("Primäre Heizungspumpe (PC0)", "Primary heating pump (PC0)"),
        enabled=True,
    ),
    _signal(
        "SRC.CUHP.CH.HC1PumpRelay",
        "circuit_1_pump_relay",
        FLAG,
        ("Heizkreispumpe (PC1)", "Heating circuit pump (PC1)"),
        group_path=_CIRCUIT_1,
    ),
    _signal(
        "SRC.CUHP.Cooling.Active",
        "cooling_active",
        FLAG,
        ("Kühlung aktiv", "Cooling active"),
        enabled=True,
    ),
    _signal(
        "SRC.CUHP.SilentModeActive",
        "silent_mode_active",
        FLAG,
        ("Flüstermodus aktiv (Signal)", "Silent mode active (signal)"),
        enabled=True,
    ),
    _signal(
        "SRC.CUHP.CH.HeatingSystemVolumeFlowLow",
        "heating_flow_low",
        FLAG,
        ("Volumenstrom Heizung zu niedrig", "Heating volume flow low"),
        enabled=True,
    ),
    _signal(
        _HP1 + "InverterOverheated",
        "inverter_overheated",
        FLAG,
        ("Inverter überhitzt", "Inverter overheated"),
        enabled=True,
    ),
    # C7-2: states declared as a name map.
    _signal(
        "SC.SeasonOpt.Mode",
        "season_mode",
        STATE,
        (
            "Aktueller Heiz-/Kühlstatus (Signal)",
            "Current heating/cooling status (signal)",
        ),
        enabled=True,
        translation_key="signal_season_mode",
        options=("heating", "idle", "cooling"),
    ),
    _signal(
        "SRC.CUHP.CH.GSOState",
        "heat_cool_state",
        STATE,
        ("Heiz-/Kühlzustand", "Heating/cooling state"),
        enabled=True,
        translation_key="signal_heat_cool",
        options=("idle", "heat", "cool"),
    ),
    _signal(
        "SRC.CUHP.SmartGridMode",
        "smart_grid_mode",
        MODE,
        ("Smart-Grid-Modus", "Smart grid mode"),
        enabled=True,
    ),
    # C7-4: measurements with a reviewed meaning.
    _signal(
        "SC.DampOutdTemp",
        "damped_outdoor_temperature",
        TEMPERATURE,
        ("Gedämpfte Außentemperatur", "Damped outdoor temperature"),
        enabled=True,
    ),
    _signal(
        _HP1 + "DripPanTemp",
        "drip_pan_temperature",
        TEMPERATURE,
        ("Kondensatwannentemperatur (TA4)", "Drip pan temperature (TA4)"),
        enabled=True,
    ),
    # O100: despite its name the heat output, not the electric power (it
    # matches the heat meter); existing entities keep their entity ID.
    _signal(
        _HP1 + "CompressorPower",
        "compressor_output",
        POWER,
        ("Heizleistung (thermisch)", "Heat output (thermal)"),
        enabled=True,
    ),
    _signal(
        _HP1 + "ExpansionValveActual",
        "expansion_valve",
        PERCENT,
        ("Expansionsventil VR1", "Expansion valve VR1"),
        enabled=True,
    ),
    _signal(
        _HP1 + "ReceiverValveActual",
        "expansion_valve_vr0",
        PERCENT,
        ("Sammlerventil (VR0)", "Receiver valve (VR0)"),
        enabled=True,
    ),
    _signal(
        _HP1 + "Timer.CompressorRestart",
        # A waiting time, not a counter: generic, so it is read hourly while
        # disabled, as before (G3).
        "compressor_start_delay_signal",
        GENERIC,
        ("Verzögerung Kompressorstart", "Compressor start delay"),
    ),
    *(
        _signal(
            _HP1 + f"Stats.Compressor{mode}",
            f"compressor_run_time_{key}",
            DURATION,
            names,
            enabled=True,
            # Static, so the suggested hours are valid also when the entity
            # is registered before its first reading.
            default_unit="s",
            suggested_unit=UnitOfTime.HOURS,
            # Cumulative, so with long-term statistics as a counter.
            counter=True,
        )
        for mode, key, names in (
            (
                "CH",
                "heating",
                ("Kompressorlaufzeit Heizen", "Compressor run time heating"),
            ),
            (
                "DHW",
                "hot_water",
                ("Kompressorlaufzeit Warmwasser", "Compressor run time hot water"),
            ),
            (
                "Cooling",
                "cooling",
                ("Kompressorlaufzeit Kühlen", "Compressor run time cooling"),
            ),
        )
    ),
    _signal(
        "SRC.HC1.FlowCtrl.PumpVolumeFlow",
        "circuit_1_volume_flow",
        FLOW,
        ("Volumenstrom (PC1)", "Flow rate (PC1)"),
        enabled=True,
        group_path=_CIRCUIT_1,
    ),
    # Second sources of readings other entities already show: named after the
    # controller, but generic and disabled like any other signal (C3).
    *(
        _signal(
            signal,
            key,
            GENERIC,
            names,
            # The relay of VW1 shows the valve's position, like VW1.
            translation_key=(
                "dhw_valve_position" if key == "dhw_valve_relay_signal" else None
            ),
        )
        for signal, key, names in (
            (
                _HP1 + "CompressorSpeedActual",
                "compressor_speed_signal",
                ("Kompressor-Istdrehzahl (Signal)", "Compressor speed (signal)"),
            ),
            (
                _HP1 + "CHPumpSpeed",
                "heating_pump_speed_signal",
                (
                    "Drehzahl primäre Heizungspumpe (PC0, Signal)",
                    "Primary heating pump speed (PC0, signal)",
                ),
            ),
            (
                "SRC.IntFlowTemp",
                "primary_supply_signal",
                (
                    "Vorlauftemperatur primär (TC1, Signal)",
                    "Primary supply temperature (TC1, signal)",
                ),
            ),
            (
                _HP1 + "ReturnTemp",
                "return_temperature_signal",
                # The return into the heat pump, not that of a heating
                # circuit.
                (
                    "Rücklauf zur Wärmepumpe (TC0, Signal)",
                    "Return to the heat pump (TC0, signal)",
                ),
            ),
            (
                "SRC.SystemPumpVolumeFlow",
                "primary_flow_signal",
                (
                    "Volumenstrom primär (PC0, Signal)",
                    "Primary flow rate (PC0, signal)",
                ),
            ),
            (
                "SRC.IntDHW.CylTemp",
                "cylinder_temperature_signal",
                (
                    "Speichertemperatur (TW1, Signal)",
                    "Cylinder temperature (TW1, signal)",
                ),
            ),
            (
                "SRC.OutdoorTemp",
                "outdoor_temperature_signal",
                ("Außentemperatur (Signal)", "Outdoor temperature (signal)"),
            ),
            (
                "SRC.RelayStatus.3WayValve",
                "dhw_valve_relay_signal",
                (
                    "Relais 3-Wege-Ventil Warmwasser (Signal)",
                    "Hot water 3-way valve relay (signal)",
                ),
            ),
            (
                "SRC.RelayStatus.CHPump",
                "heating_pump_relay_signal",
                (
                    "Relais primäre Heizungspumpe (Signal)",
                    "Primary heating pump relay (signal)",
                ),
            ),
        )
    ),
    _signal(
        "SC.HC1.FlowTempSetp",
        "circuit_1_supply_setpoint_signal",
        GENERIC,
        ("Vorlauf-Sollwert (Signal)", "Supply setpoint (signal)"),
        group_path=_CIRCUIT_1,
    ),
    _signal(
        "SRC.HC1.FlowCtrl.ReqFlowTemp",
        "circuit_1_requested_supply_signal",
        GENERIC,
        (
            "Angeforderte Vorlauftemperatur (Signal)",
            "Requested supply temperature (signal)",
        ),
        group_path=_CIRCUIT_1,
    ),
    # Controller signals whose meaning follows from their path and the
    # recorded values (0.9.1): named instead of showing the signal path.
    # They stay generic, disabled diagnostic entities like every other signal;
    # only their names change. Signals whose meaning is open keep the path as
    # their name.
    *(
        _signal(signal, key, GENERIC, names)
        for signal, key, names in (
            (
                "SRC.CHPumpModulation",
                "heating_pump_modulation_signal",
                (
                    "Modulation primäre Heizungspumpe (PC0, Signal)",
                    "Primary heating pump modulation (PC0, signal)",
                ),
            ),
            (
                _HP1 + "CompressorSpeedMax",
                "compressor_speed_max_signal",
                ("Maximale Kompressordrehzahl", "Maximum compressor speed"),
            ),
            (
                "SRC.CUHP.Additional.ExternBlocked",
                "auxiliary_heater_blocked_signal",
                ("Zuheizer extern gesperrt", "Auxiliary heater blocked externally"),
            ),
            (
                "SRC.CUHP.CH.ExternBlocked",
                "heating_blocked_signal",
                ("Heizen extern gesperrt", "Heating blocked externally"),
            ),
            (
                "SRC.CUHP.DHW.ExternBlocked",
                "hot_water_blocked_signal",
                ("Warmwasser extern gesperrt", "Hot water blocked externally"),
            ),
            (
                _HP1 + "CompressorExtBlocked",
                "compressor_blocked_signal",
                ("Kompressor extern gesperrt", "Compressor blocked externally"),
            ),
            (
                "SRC.CUHP.HMI.BuzzerActive",
                "buzzer_active_signal",
                ("Summer aktiv", "Buzzer active"),
            ),
            (
                "GWEEBUS.Status",
                "eebus_status_signal",
                ("EEBus-Status", "EEBus status"),
            ),
            (
                "GWEEBUS.CommissioningStatus",
                "eebus_commissioning_signal",
                ("EEBus-Inbetriebnahmestatus", "EEBus commissioning status"),
            ),
            (
                "SRC.CUHP.Stats.ControlUnit",
                "controller_operating_time_signal",
                ("Betriebszeit Regler", "Controller operating time"),
            ),
            (
                _HP1 + "BrineTempHeatingLow",
                "brine_too_cold_signal",
                ("Soletemperatur zu niedrig", "Brine temperature too low"),
            ),
            (
                _HP1 + "CollectorCircuitPressureSwitch",
                "collector_pressure_switch_signal",
                ("Druckschalter Kollektorkreis", "Collector circuit pressure switch"),
            ),
            (
                "SRC.RelayStatus.Fan",
                "fan_relay_signal",
                ("Relais Lüfter", "Fan relay"),
            ),
            (
                "SRC.RelayStatus.GasValve1",
                "gas_valve_1_relay_signal",
                ("Relais Gasventil 1", "Gas valve 1 relay"),
            ),
            (
                "SRC.RelayStatus.GasValve2",
                "gas_valve_2_relay_signal",
                ("Relais Gasventil 2", "Gas valve 2 relay"),
            ),
            (
                _HP1 + "Stats.CompStartsCooling",
                "compressor_starts_cooling_signal",
                ("Kompressorstarts Kühlen", "Compressor starts cooling"),
            ),
        )
    ),
    *(
        _signal(
            signal,
            key,
            GENERIC,
            names,
            group_path=_CIRCUIT_1,
        )
        for signal, key, names in (
            (
                "SC.HC1.MaxFlowTempSetp",
                "circuit_1_max_supply_signal",
                (
                    "Maximale Vorlauftemperatur (Signal)",
                    "Maximum supply temperature (signal)",
                ),
            ),
            (
                "SC.HC1.RTSD.CurrentRoomTempSetp",
                "circuit_1_room_setpoint_signal",
                (
                    "Aktueller Raum-Sollwert (Signal)",
                    "Current room setpoint (signal)",
                ),
            ),
            (
                "SC.HC1.HolidayMode",
                "circuit_1_holiday_mode_signal",
                ("Urlaubsmodus", "Holiday mode"),
            ),
            (
                "SRC.HC1.FlowCtrl.PumpRequest",
                "circuit_1_pump_request_signal",
                ("Pumpenanforderung (PC1)", "Pump request (PC1)"),
            ),
            (
                "SRC.CUHP.CH.HC1PumpSpeed",
                "circuit_1_pump_speed_signal",
                (
                    "Drehzahl Heizkreispumpe (PC1)",
                    "Heating circuit pump speed (PC1)",
                ),
            ),
        )
    ),
    # G2: signals of heating circuit 1 whose meaning the manufacturer's
    # manuals give: the dew point the controller keeps for cooling (from the
    # humidity of a room controller), the readings of a second room remote of
    # the circuit and the supply temperature at its mixing module (TC1 of the
    # module). Enabled like other temperatures; a marker shows no value.
    *(
        _signal(signal, key, kind, names, enabled=True, group_path=_CIRCUIT_1)
        for signal, key, kind, names in (
            (
                "SC.HC1.DewPointTemperature",
                "circuit_1_dew_point",
                TEMPERATURE,
                ("Taupunkttemperatur", "Dew point temperature"),
            ),
            (
                "HC1ROOMREMOTESECOND.IntRoomTemp",
                "circuit_1_second_remote_room_temperature",
                TEMPERATURE,
                (
                    "Raumtemperatur (zweite Fernbedienung)",
                    "Room temperature (second remote)",
                ),
            ),
            (
                "HC1ROOMREMOTESECOND.RelativeHumidity",
                "circuit_1_second_remote_humidity",
                HUMIDITY,
                ("Luftfeuchte (zweite Fernbedienung)", "Humidity (second remote)"),
            ),
            (
                "HC1ROOMREMOTESECOND.DewPointTemperature",
                "circuit_1_second_remote_dew_point",
                TEMPERATURE,
                (
                    "Taupunkttemperatur (zweite Fernbedienung)",
                    "Dew point temperature (second remote)",
                ),
            ),
            (
                "HC1MOD.FlowTemp",
                "circuit_1_mixing_module_supply",
                TEMPERATURE,
                (
                    "Vorlauftemperatur (Mischermodul)",
                    "Supply temperature (mixing module)",
                ),
            ),
        )
    ),
    # G2: the mixer position and the pump request of the mixing module are
    # second sources (the circuit's mixer position, the pump request PC1), so
    # generic and disabled like the other ones.
    *(
        _signal(signal, key, GENERIC, names, group_path=_CIRCUIT_1)
        for signal, key, names in (
            (
                "HC1MOD.FlowCtrl.MixerPosition",
                "circuit_1_mixer_position_signal",
                ("Mischerstellung (Signal)", "Mixer position (signal)"),
            ),
            (
                "HC1MOD.FlowCtrl.PumpRequest",
                "circuit_1_mixing_module_pump_request_signal",
                ("Pumpenanforderung (Mischermodul)", "Pump request (mixing module)"),
            ),
        )
    ),
    # G2: the siphon fill program of a gas condensing boiler (after the
    # commissioning or a long standstill), named after the manuals.
    _signal(
        "SRC.SiphonFillModeActive",
        "siphon_fill_active_signal",
        GENERIC,
        ("Siphonfüllprogramm aktiv", "Siphon fill program active"),
    ),
    # 0.9.2: signals whose meaning follows from the manufacturer's manuals,
    # the gateway's own state names or the recorded values of a real
    # installation. Like the ones above, only their names change: they stay
    # generic, disabled diagnostic entities, and their form (on/off state,
    # state, number) still comes from the answer.
    *(
        _signal(signal, key, GENERIC, names)
        for signal, key, names in (
            (
                "SC.DHW1.HolidayModeNew",
                "dhw_holiday_mode_signal",
                ("Warmwasser \N{EN DASH} Urlaubsmodus", "Hot water holiday mode"),
            ),
            (
                "SRC.AirPurgeModeActive",
                "air_purge_active_signal",
                ("Entlüftungsprogramm aktiv", "Air purge mode active"),
            ),
            (
                _HP1 + "HeatUpSequence",
                "compressor_start_up_sequence_signal",
                (
                    "Kompressor \N{EN DASH} Anlaufsequenz",
                    "Compressor start-up sequence",
                ),
            ),
            *(
                (
                    f"SRC.CUHP.PC{pump}ConnectedToLIN",
                    f"pump_pc{pump}_lin_signal",
                    (
                        f"Pumpe PC{pump} am LIN-Bus angeschlossen",
                        f"Pump PC{pump} connected to LIN bus",
                    ),
                )
                for pump in (0, 1, 2)
            ),
            (
                "SRC.CUHP.StartUpCheck",
                "startup_check_signal",
                ("Regler \N{EN DASH} Start-up-Prüfung", "Controller start-up check"),
            ),
            (
                "SRC.RelativeTime",
                "relative_time_signal",
                (
                    "Reglerzeit relativ (Minutenzähler)",
                    "Controller relative time (minute counter)",
                ),
            ),
            (
                "SC.DHW1.SD.ExtraActive",
                "dhw_extra_setpoint_logic_signal",
                (
                    "Warmwasser \N{EN DASH} Extra aktiv (Sollwertbildung)",
                    "Hot water extra active (setpoint logic)",
                ),
            ),
            (
                "SRC.CUHP.EM.UsedLowerFlowTempSetp",
                "energy_manager_lower_supply_signal",
                (
                    "Energiemanagement \N{EN DASH} unterer Vorlaufsollwert",
                    "Energy management lower supply setpoint",
                ),
            ),
            (
                "SRC.CUHP.EM.UsedUpperFlowTempSetp",
                "energy_manager_upper_supply_signal",
                (
                    "Energiemanagement \N{EN DASH} oberer Vorlaufsollwert",
                    "Energy management upper supply setpoint",
                ),
            ),
            (
                "SRC.CUHP.HMI.AddElectricActive",
                "auxiliary_heater_display_signal",
                (
                    "Elektrischer Zuheizer aktiv (Anzeige)",
                    "Electric auxiliary heater active (display)",
                ),
            ),
            (
                _HP1 + "Additional.AlarmInput",
                "auxiliary_heater_alarm_signal",
                ("Zuheizer \N{EN DASH} Alarmeingang", "Auxiliary heater alarm input"),
            ),
            (
                _HP1 + "CompressorStartTemp",
                "compressor_start_temperature_signal",
                (
                    "Kompressor \N{EN DASH} Starttemperatur",
                    "Compressor start temperature",
                ),
            ),
            (
                _HP1 + "DHWHeater",
                "dhw_electric_heater_signal",
                ("Warmwasser \N{EN DASH} Elektroheizstab", "Hot water electric heater"),
            ),
            (
                _HP1 + "HeatingCable",
                "heating_cable_signal",
                ("Heizband", "Heating cable"),
            ),
            (
                _HP1 + "HighOutdoorTempStopCooling",
                "cooling_stop_high_outdoor_signal",
                (
                    "Kühlen gestoppt: Außentemperatur zu hoch",
                    "Cooling stopped: outdoor temperature too high",
                ),
            ),
            (
                _HP1 + "HighOutdoorTempStopHeating",
                "heating_stop_high_outdoor_signal",
                (
                    "Heizen gestoppt: Außentemperatur zu hoch",
                    "Heating stopped: outdoor temperature too high",
                ),
            ),
            (
                _HP1 + "LowOutdoorTempStopCooling",
                "cooling_stop_low_outdoor_signal",
                (
                    "Kühlen gestoppt: Außentemperatur zu niedrig",
                    "Cooling stopped: outdoor temperature too low",
                ),
            ),
            (
                _HP1 + "LowOutdoorTempStopHeating",
                "heating_stop_low_outdoor_signal",
                (
                    "Heizen gestoppt: Außentemperatur zu niedrig",
                    "Heating stopped: outdoor temperature too low",
                ),
            ),
            (
                _HP1 + "MinCoolingTempSetpoint",
                "minimum_cooling_supply_signal",
                (
                    "Kühlen \N{EN DASH} Mindest-Vorlaufsollwert",
                    "Minimum cooling supply setpoint",
                ),
            ),
            (
                _HP1 + "Timer.TDWarmKeeping",
                "disinfection_hold_timer_signal",
                (
                    "Thermische Desinfektion \N{EN DASH} Haltezeit-Timer",
                    "Thermal disinfection hold timer",
                ),
            ),
            (
                "SRC.IntDHW.CircPumpStatus",
                "dhw_circulation_pump_signal",
                (
                    "Warmwasser \N{EN DASH} Zirkulationspumpe",
                    "Hot water circulation pump",
                ),
            ),
            (
                "SRC.IntDHW.ExtraActive",
                "dhw_extra_generator_signal",
                (
                    "Warmwasser \N{EN DASH} Extra aktiv (Wärmeerzeuger)",
                    "Hot water extra active (generator)",
                ),
            ),
            # Signals of a brine-to-water heat pump: named after the signal
            # and the readings of the same controller named above. The
            # digital inputs are named as inputs: the same controller serves
            # several kinds of heat pump, so an input says nothing about the
            # kind of the plant.
            (
                _HP1 + "HighPressureSwitch",
                "high_pressure_switch_signal",
                ("Hochdruckschalter", "High-pressure switch"),
            ),
            (
                "SRC.CUHP.SummaryAlarm",
                "summary_alarm_signal",
                ("Sammelalarm", "Summary alarm"),
            ),
            (
                "SRC.CUHP.HMI.EVUActive",
                "utility_block_display_signal",
                (
                    "EVU-Sperre aktiv (Anzeige)",
                    "Utility power block active (display)",
                ),
            ),
            (
                "SRC.DigInput.ExtCutOff",
                "digital_input_external_cut_off_signal",
                (
                    "Digitaler Eingang: externe Abschaltung",
                    "Digital input: external cut-off",
                ),
            ),
            (
                "SRC.DigInput.AirPressureSwitch",
                "digital_input_air_pressure_switch_signal",
                (
                    "Digitaler Eingang: Luftdruckschalter",
                    "Digital input: air pressure switch",
                ),
            ),
            (
                "SRC.DigInput.OilTemperatureHigh",
                "digital_input_oil_temperature_signal",
                (
                    "Digitaler Eingang: Öltemperatur hoch",
                    "Digital input: oil temperature high",
                ),
            ),
            (
                _HP1 + "CompressorSetpoint",
                "compressor_setpoint_signal",
                ("Kompressor-Sollwert", "Compressor setpoint"),
            ),
            (
                "SRC.CUHP.CH.HeatingSystemVolumetricFlow",
                "heating_system_flow_signal",
                ("Volumenstrom Heizungsanlage", "Heating system flow rate"),
            ),
        )
    ),
    # The "permitted" signals of the heat pump: the gateway declares them as
    # true/false text, so they are on/off states, never a temperature, even
    # though their names end in "Temp". The two outdoor air ones fit the
    # permitted outdoor air range of the heat pump; the meaning of the other
    # two is open, so they keep the signal path as their name.
    *(
        _signal(_HP1 + signal, key, GENERIC, names, flag_only=True)
        for signal, key, names in (
            (
                "HighestPermittedAirTemp",
                "outdoor_above_permitted_range_signal",
                (
                    "Außentemperatur über zulässigem Bereich (Wärmepumpe)",
                    "Outdoor temperature above permitted range (heat pump)",
                ),
            ),
            (
                "LowestPermittedAirTemp",
                "outdoor_below_permitted_range_signal",
                (
                    "Außentemperatur unter zulässigem Bereich (Wärmepumpe)",
                    "Outdoor temperature below permitted range (heat pump)",
                ),
            ),
        )
    ),
    _define(
        # G2: of every heat pump, named by the whole signal ID.
        r"/signals/(SRC\.CUHP\.HP\d+\.(?:HighestPermittedTemp|LowestPermittedFlowTemp))",
        "permitted_limit_signal",
        GENERIC,
        ("Signal {}", "Signal {}"),
        flag_only=True,
    ),
    _define(
        r"/signals/SC\.HolidayNew\.(\d+)\.State",
        "holiday_slot_state_signal",
        GENERIC,
        ("Urlaubsplatz {} Status", "Holiday slot {} state"),
    ),
    # C7-3: the parts of the installation date (the date itself is derived).
    *(
        _signal(
            f"SC.InstallationDate.{part}",
            f"installation_date_{part.lower()}",
            GENERIC,
            names,
        )
        for part, names in (
            ("Day", ("Installationsdatum (Tag)", "Installation date (day)")),
            ("Month", ("Installationsdatum (Monat)", "Installation date (month)")),
            ("Year", ("Installationsdatum (Jahr)", "Installation date (year)")),
        )
    ),
)


# G2: the signals of heating circuit 1, hot water circuit 1 and heat pump 1
# exist for further circuits and heat pumps as well (HC2 to HC4, DHW2, HP2 and
# more, in the controller's own numbering): the same meaning, form and default
# activation, each named in the group of its circuit or heat source
# ("Heating circuit 2 \N{EN DASH} Supply setpoint (signal)"). Heating circuit
# 1, hot water circuit 1 and heat pump 1 keep their definitions, so their
# names, unique IDs and entity IDs stay.
_NUMBER = r"(?P<n>[2-9]|[1-9][0-9]+)"
_HEAT_PUMP_GROUP = "/heatSources/hs{}"
# The token of the first one in the signal ID, its numbered form, the group
# path of a number and how the key changes (prefix removed, prefix added).
_NUMBERED_FAMILIES = (
    ("HC1", "HC", "/heatingCircuits/hc{}", "circuit_1_", "circuit_n_"),
    ("DHW1", "DHW", "/dhwCircuits/dhw{}", "dhw_", "dhw_n_"),
    ("HP1", "HP", _HEAT_PUMP_GROUP, "", "heat_pump_n_"),
)
# Names that name heating circuit 1's pump (PC1) or the hot water circuit:
# another circuit has a pump of its own and its group names the circuit.
_NUMBERED_NAMES = {
    "circuit_1_volume_flow": ("Volumenstrom", "Flow rate"),
    "circuit_1_pump_relay": (
        "Heizkreispumpe (Relais)",
        "Heating circuit pump (relay)",
    ),
    "circuit_1_pump_request_signal": ("Pumpenanforderung", "Pump request"),
    "circuit_1_pump_speed_signal": (
        "Drehzahl Heizkreispumpe",
        "Heating circuit pump speed",
    ),
    "dhw_holiday_mode_signal": ("Urlaubsmodus", "Holiday mode"),
    "dhw_extra_setpoint_logic_signal": (
        "Extra aktiv (Sollwertbildung)",
        "Extra active (setpoint logic)",
    ),
}


def _numbered(definition: LocalOnlyDefinition) -> LocalOnlyDefinition | None:
    """G2: the definition of the same signal of a further circuit or heat pump."""
    source = definition.pattern.pattern
    if definition.pattern.groups:
        return None  # named from the path already (for example "Signal {}")
    for token, numbered, group, removed, added in _NUMBERED_FAMILIES:
        if token in source:
            return replace(
                definition,
                pattern=re.compile(source.replace(token, numbered + _NUMBER, 1)),
                key=added + definition.key.removeprefix(removed),
                names=_NUMBERED_NAMES.get(definition.key, definition.names),
                group_path=group,
            )
    return None


NUMBERED_SIGNALS: tuple[LocalOnlyDefinition, ...] = tuple(
    numbered
    for definition in CONTROLLER_SIGNALS
    if (numbered := _numbered(definition)) is not None
)


# B2: a reading of heat source 2 or a further one, named in the group of its
# path (a documented reading, a reviewed one of a heat source).
_FURTHER_HEAT_SOURCE = re.compile(r"/heatSources/hs" + _NUMBER + r"/.+")


def heat_pump_number(definition: LocalOnlyDefinition, path: str) -> str | None:
    """G2 (m20): the number of a signal or reading of heat pump 2 or a
    further one.

    B2: also a reading of heat source 2 or a further one named in the group
    of its path (``/heatSources/hs2/brineCircuit/pressure``). Like the
    signals of that heat pump it is always named "Heat pump N", never "Heat
    generator N" while the type of the heat source is not read yet: the name
    of a new entity, and with it its entity ID, does not depend on the order
    of the reads. Heat source 2 and further ones of a plant with the local
    access are heat pumps (a cascade; the heat pump of a hybrid system).
    """
    if definition.group_path is None:
        found = _FURTHER_HEAT_SOURCE.fullmatch(path)
        return found["n"] if found is not None else None
    if definition.group_path != _HEAT_PUMP_GROUP:
        return None
    match = definition.pattern.fullmatch(path)
    if match is None or "n" not in definition.pattern.groupindex:
        return None
    return match["n"]


def group_path_for(definition: LocalOnlyDefinition, path: str) -> str | None:
    """The path whose group names the entity (P16e); for a numbered circuit or
    heat pump that of its number (G2)."""
    template = definition.group_path
    if template is None or "{}" not in template:
        return template
    match = definition.pattern.fullmatch(path)
    if match is None or "n" not in definition.pattern.groupindex:
        return None
    return template.format(match["n"])


_ODU = ("Außeneinheit Temperatur {}", "Outdoor unit temperature {}")
HYBRID_SIGNALS: tuple[LocalOnlyDefinition, ...] = (
    *(
        _hybrid(
            f"ODUMONITOR.{sensor}Temp",
            f"hybrid_odu_{sensor.lower()}",
            TEMPERATURE,
            (_ODU[0].format(sensor), _ODU[1].format(sensor)),
            "°C",
        )
        for sensor in (
            "JR0",
            "JR1",
            "TA4",
            "TC0",
            "TC3",
            "TL2",
            "TR1",
            "TR3",
            "TR4",
            "TR5",
            "TR6",
        )
    ),
    _hybrid(
        "TempFlowHeatPump",
        "hybrid_heat_pump_supply",
        TEMPERATURE,
        ("Vorlauftemperatur Wärmepumpe", "Heat pump supply temperature"),
        "°C",
    ),
    _hybrid(
        "TempReturnHeatPump",
        "hybrid_heat_pump_return",
        TEMPERATURE,
        ("Rücklauftemperatur Wärmepumpe", "Heat pump return temperature"),
        "°C",
    ),
    _hybrid(
        "TempSysReturn",
        "hybrid_system_return",
        TEMPERATURE,
        ("Rücklauftemperatur Anlage", "System return temperature"),
        "°C",
    ),
    _hybrid(
        "TempMaxHp",
        "hybrid_heat_pump_max_supply",
        TEMPERATURE,
        (
            "Höchste Vorlauftemperatur Wärmepumpe",
            "Heat pump maximum supply temperature",
        ),
        "°C",
    ),
    _hybrid(
        "HighestPermittedTemp",
        "hybrid_highest_permitted",
        TEMPERATURE,
        ("Höchste zulässige Temperatur", "Highest permitted temperature"),
        "°C",
        flag=(
            "Höchste zulässige Temperatur erreicht",
            "Highest permitted temperature reached",
        ),
    ),
    _hybrid(
        "LowOutdoorTempStopHeating",
        "hybrid_heating_stop_low",
        TEMPERATURE,
        ("Heizgrenze untere Außentemperatur", "Heating limit, low outdoor temperature"),
        "°C",
        flag=(
            "Heizstopp wegen niedriger Außentemperatur",
            "Heating stopped by low outdoor temperature",
        ),
    ),
    _hybrid(
        "HighOutdoorTempStopHeating",
        "hybrid_heating_stop_high",
        TEMPERATURE,
        ("Heizgrenze obere Außentemperatur", "Heating limit, high outdoor temperature"),
        "°C",
        flag=(
            "Heizstopp wegen hoher Außentemperatur",
            "Heating stopped by high outdoor temperature",
        ),
    ),
    _hybrid(
        "PumpSpeedSetp",
        "hybrid_pump_speed_setpoint",
        PERCENT,
        ("Pumpendrehzahl Sollwert", "Pump speed setpoint"),
        "%",
    ),
    _hybrid(
        "ODUMONITOR.CompressorSpeedCurr",
        "hybrid_odu_compressor_speed",
        PERCENT,
        ("Kompressordrehzahl Außeneinheit", "Outdoor unit compressor speed"),
        "%",
    ),
    _hybrid(
        "CAN.CompressorSetp",
        "hybrid_compressor_setpoint",
        PERCENT,
        ("Kompressordrehzahl Sollwert", "Compressor speed setpoint"),
        "%",
    ),
    _hybrid(
        "CAN.PositionVR1",
        "hybrid_valve_vr1",
        PERCENT,
        ("Ventilstellung VR1", "Valve position VR1"),
        "%",
    ),
    _hybrid(
        "TimeTillNextCompressorStart",
        "hybrid_time_to_compressor_start",
        DURATION,
        ("Zeit bis zum Kompressorstart", "Time until compressor start"),
        "min",
    ),
    _hybrid(
        "TimeTillNextCompressorStop",
        "hybrid_time_to_compressor_stop",
        DURATION,
        ("Zeit bis zum Kompressorstopp", "Time until compressor stop"),
        "min",
    ),
    _hybrid(
        "OpTimeCompressorHeating",
        "hybrid_compressor_hours_heating",
        DURATION,
        ("Kompressorlaufzeit Heizen", "Compressor run time heating"),
        "h",
        counter=True,
    ),
    _hybrid(
        "OpTimeCompressorDHW",
        "hybrid_compressor_hours_hot_water",
        DURATION,
        ("Kompressorlaufzeit Warmwasser", "Compressor run time hot water"),
        "h",
        counter=True,
    ),
    _hybrid(
        "SmartGridMode",
        "hybrid_smart_grid_mode",
        MODE,
        ("Smart-Grid-Modus", "Smart grid mode"),
    ),
    _hybrid(
        "EmergencyModeStatus",
        "hybrid_emergency_mode",
        READING,
        ("Notbetrieb", "Emergency mode"),
    ),
    _hybrid("PumpOn", "hybrid_pump", FLAG, ("Pumpe", "Pump")),
    _hybrid("CAN.DefrostActive", "hybrid_defrost", FLAG, ("Abtauen", "Defrosting")),
    _hybrid(
        "CAN.FourWayValveActive",
        "hybrid_four_way_valve",
        FLAG,
        ("4-Wege-Ventil", "4-way valve"),
    ),
    _hybrid(
        "CAN.DripPanHeaterActive",
        "hybrid_drip_pan_heater",
        FLAG,
        ("Kondensatwannenheizung", "Drip pan heater"),
    ),
    _hybrid(
        "LowNoiseModeActive",
        "hybrid_low_noise",
        FLAG,
        ("Leiser Betrieb", "Low-noise operation"),
    ),
    _hybrid(
        "HeatUpSequence",
        "hybrid_heat_up_sequence",
        FLAG,
        ("Aufheizsequenz", "Heat-up sequence"),
    ),
    _hybrid(
        "CompSpeedLimitedDueToSilentMode",
        "hybrid_compressor_limited",
        FLAG,
        (
            "Kompressor durch leisen Betrieb begrenzt",
            "Compressor limited by low-noise operation",
        ),
    ),
)


HS = r"/heatSources/hs\d+"
REFRIGERANT = HS + "/refrigerant"
VENTILATION = r"/ventilation/zone\d+"
CATALOG: tuple[LocalOnlyDefinition, ...] = (
    # Enabled: readings useful in everyday operation.
    _define(
        "/heatSources/currentSupplySetpoint",
        "supply_setpoint",
        TEMPERATURE,
        ("Vorlauf-Sollwert aktuell", "Current supply setpoint"),
        enabled=True,
    ),
    _define(
        HS + "/pumpVolumeFlow",
        "volume_flow",
        FLOW,
        ("Volumenstrom primär (PC0)", "Primary flow rate (PC0)"),
        enabled=True,
    ),
    _define(
        "/heatSources/compressor/powerElecActual",
        "compressor_power",
        POWER,
        ("Elektrische Leistung Kompressor", "Compressor electric power"),
        enabled=True,
    ),
    _define(
        "/heatSources/eHeater/powerElecActual",
        "electric_heater_power",
        POWER,
        ("Leistung Zuheizer", "Auxiliary heater power"),
        enabled=True,
    ),
    _define(
        REFRIGERANT + "/status",
        "refrigerant_status",
        STATE,
        ("Kältekreis-Status", "Refrigerant circuit status"),
        enabled=True,
        translation_key="refrigerant_status",
        options=(
            "idle",
            "startup",
            "heating",
            "cooling",
            "defrost",
            "passive_defrost",
            "shutoff",
            "alarm",
            "test_mode",
            # C5: also declared by the gateways (for example firmware 15.00.01).
            "off",
            "dhw",
            "pool",
            "pool_heat",
        ),
    ),
    _define(
        "/heatSources/dhw/cylinderTemperature",
        "cylinder_temperature",
        TEMPERATURE,
        ("Speichertemperatur (TW1)", "Cylinder temperature (TW1)"),
        # C3: the same temperature as the hot water temperature entity.
        enabled=False,
    ),
    _define(
        r"/heatingCircuits/hc\d+/pumpStatus",
        "circuit_pump",
        STATE,
        ("Heizkreispumpe", "Heating circuit pump"),
        enabled=True,
        translation_key="on_off_state",
        options=("on", "off"),
    ),
    _define(
        r"/dhwCircuits/dhw\d+/tdrunningStatus",
        "disinfection_running",
        STATE,
        ("Thermische Desinfektion läuft", "Thermal disinfection running"),
        enabled=True,
        translation_key="on_off_state",
        options=("on", "off"),
    ),
    _define(
        "/system/powerConstraints/silentMode/status",
        "silent_mode",
        STATE,
        ("Flüstermodus", "Silent mode"),
        enabled=True,
        translation_key="pv_contact_state",
        options=("active", "inactive"),
    ),
    _define(
        "/system/powerConstraints/externalInputs/appliancePowerBlock/status",
        "utility_block",
        STATE,
        ("EVU-Sperre", "Utility power block"),
        enabled=True,
        translation_key="pv_contact_state",
        options=("active", "inactive"),
    ),
    # Which parts a power limitation affects: every domain the controller
    # reports. Only the three limitation states are translated; any other
    # state is shown as reported. Disabled by default.
    *(
        _define(
            f"/system/powerConstraints/affectedDomain/{domain}",
            f"power_constraint_{key}",
            STATE,
            names,
            translation_key="power_constraint_domain",
            options=POWER_CONSTRAINT_STATES,
            reported_states=True,
        )
        for domain, key, names in (
            (
                "additionalHeaterCh",
                "additional_heater_ch",
                (
                    "Leistungsbegrenzung: Zuheizer Heizung",
                    "Power limitation: auxiliary heater heating",
                ),
            ),
            (
                "additionalHeaterDhwTank",
                "additional_heater_dhw_tank",
                (
                    "Leistungsbegrenzung: Zuheizer Warmwasserspeicher",
                    "Power limitation: auxiliary heater hot water tank",
                ),
            ),
            (
                "additionalHeaterPrimaryCircuit",
                "additional_heater_primary_circuit",
                (
                    "Leistungsbegrenzung: Zuheizer Primärkreis",
                    "Power limitation: auxiliary heater primary circuit",
                ),
            ),
            (
                "refrigerantCircuit",
                "refrigerant_circuit",
                (
                    "Leistungsbegrenzung: Kältekreis",
                    "Power limitation: refrigerant circuit",
                ),
            ),
            # X117: the heating, cooling, hot water and pool domains.
            ("ch", "ch", ("Leistungsbegrenzung: Heizung", "Power limitation: heating")),
            (
                "cooling",
                "cooling",
                ("Leistungsbegrenzung: Kühlung", "Power limitation: cooling"),
            ),
            (
                "dhw",
                "dhw",
                ("Leistungsbegrenzung: Warmwasser", "Power limitation: hot water"),
            ),
            ("pool", "pool", ("Leistungsbegrenzung: Pool", "Power limitation: pool")),
        )
    ),
    # X117: the other states of power constraints the controller reports,
    # each active or inactive like the silent mode and the utility block;
    # disabled by default like the affected domains. The meaning of the
    # states is expected, untested on a real installation.
    *(
        _define(
            f"/system/powerConstraints/{path}",
            key,
            STATE,
            names,
            translation_key="pv_contact_state",
            options=("active", "inactive"),
        )
        for path, key, names in (
            (
                "dhwReduceTempOnAlarm/status",
                "power_constraint_dhw_reduce_on_alarm",
                ("Warmwasser-Absenkung bei Störung", "Hot water reduction on alarm"),
            ),
            (
                "externalInputs/additionalHeaterBlock/status",
                "external_input_auxiliary_heater_block",
                (
                    "Externer Eingang: Zuheizer-Sperre",
                    "External input: auxiliary heater block",
                ),
            ),
            (
                "externalInputs/appliancePowerLimit/status",
                "external_input_power_limit",
                (
                    "Externer Eingang: Leistungsbegrenzung",
                    "External input: power limit",
                ),
            ),
            (
                "externalInputs/coolingBlock/status",
                "external_input_cooling_block",
                ("Externer Eingang: Kühlsperre", "External input: cooling block"),
            ),
            (
                "externalInputs/dhwBlock/status",
                "external_input_dhw_block",
                (
                    "Externer Eingang: Warmwassersperre",
                    "External input: hot water block",
                ),
            ),
            (
                "externalInputs/heatingBlock/status",
                "external_input_heating_block",
                ("Externer Eingang: Heizsperre", "External input: heating block"),
            ),
            (
                "externalInputs/pv/status",
                "external_input_pv",
                ("Externer Eingang: Photovoltaik", "External input: photovoltaics"),
            ),
            (
                "highSourceTempStopCooling/status",
                "high_source_temperature_stop_cooling",
                (
                    "Kühlstopp: Quellentemperatur zu hoch",
                    "Cooling stop: source temperature too high",
                ),
            ),
            (
                "highSourceTempStopHeating/status",
                "high_source_temperature_stop_heating",
                (
                    "Heizstopp: Quellentemperatur zu hoch",
                    "Heating stop: source temperature too high",
                ),
            ),
            (
                "lowSourceTempStopCooling/status",
                "low_source_temperature_stop_cooling",
                (
                    "Kühlstopp: Quellentemperatur zu niedrig",
                    "Cooling stop: source temperature too low",
                ),
            ),
            (
                "lowSourceTempStopHeating/status",
                "low_source_temperature_stop_heating",
                (
                    "Heizstopp: Quellentemperatur zu niedrig",
                    "Heating stop: source temperature too low",
                ),
            ),
            (
                "maintenanceMode/status",
                "maintenance_mode",
                ("Wartungsmodus", "Maintenance mode"),
            ),
            (
                "powerElecDesired/status",
                "power_elec_desired",
                ("Elektrische Leistungsvorgabe", "Electrical power target"),
            ),
            (
                "powerElecLimitation/status",
                "power_elec_limitation_status",
                ("Elektrische Leistungsbegrenzung", "Electrical power limitation"),
            ),
            (
                "powerGuard/status",
                "power_guard_status",
                ("Leistungswächter (Status)", "Power guard (status)"),
            ),
            (
                "userAdditionalHeaterBlock/status",
                "user_auxiliary_heater_block",
                (
                    "Zuheizer vom Benutzer gesperrt",
                    "Auxiliary heater blocked by the user",
                ),
            ),
        )
    ),
    # The refrigerant circuit temperatures. Since 0.9.0-alpha.6 the ones a
    # hydraulic view of the heat pump shows are enabled (hot gas TR6, liquid
    # line heating TR3, high and low pressure JR1/JR0, suction line TR5); the
    # compressor and the liquid line cooling temperature stay disabled.
    # TR3 and TR4 are liquid line temperatures ("liquid pipe" in the API
    # documentation), not the condensing temperature, which JR1 gives: while
    # heating, TR3 reads the liquid behind the water-side heat exchanger and
    # TR4, at the evaporator inlet, about the low-pressure temperature (JR0).
    *(
        _define(REFRIGERANT + "/" + name, key, TEMPERATURE, names, enabled=enabled)
        for name, key, names, enabled in (
            (
                "compressorTemp",
                "compressor_temperature",
                ("Kompressortemperatur", "Compressor temperature"),
                False,
            ),
            (
                "highPressureTemp",
                "high_pressure_temperature",
                ("Hochdrucktemperatur (JR1)", "High-pressure temperature (JR1)"),
                True,
            ),
            (
                "hotGasTemp",
                "hot_gas_temperature",
                ("Heißgastemperatur (TR6)", "Hot gas temperature (TR6)"),
                True,
            ),
            (
                "liquidPipeCoolingTemp",
                "liquid_line_cooling",
                (
                    "Temperatur Flüssigkeitsleitung Kühlen (TR4)",
                    "Liquid line temperature cooling (TR4)",
                ),
                False,
            ),
            (
                "liquidPipeHeatingTemp",
                "liquid_line_heating",
                (
                    "Temperatur Flüssigkeitsleitung Heizen (TR3)",
                    "Liquid line temperature heating (TR3)",
                ),
                True,
            ),
            (
                "lowPressureTemp",
                "low_pressure_temperature",
                ("Niederdrucktemperatur (JR0)", "Low-pressure temperature (JR0)"),
                True,
            ),
            (
                "suctionGasTemp",
                "suction_gas_temperature",
                ("Temperatur Saugleitung (TR5)", "Suction line temperature (TR5)"),
                True,
            ),
        )
    ),
    # Enabled since 0.9.0-alpha.6: the air intake (TL2) and the primary
    # supply temperature (TC1), the source and the flow of the heat pump.
    _define(
        "/heatSources/sensors/evaporatorTemp_tl2",
        "evaporator_temperature",
        TEMPERATURE,
        ("Luftansaugtemperatur (TL2)", "Air intake temperature (TL2)"),
        enabled=True,
    ),
    # Enabled since 0.9.0-alpha.6: the fan and the primary heating pump
    # speeds. The compressor speed stays disabled: it is practically
    # the enabled compressor modulation.
    _define(
        HS + "/oduFanSpeed",
        "outdoor_fan_speed",
        PERCENT,
        ("Lüfterdrehzahl Außeneinheit (PL3)", "Outdoor unit fan speed (PL3)"),
        enabled=True,
    ),
    _define(
        REFRIGERANT + "/heatCarrierPumpSpeed",
        "heat_carrier_pump_speed",
        PERCENT,
        ("Drehzahl primäre Heizungspumpe (PC0)", "Primary heating pump speed (PC0)"),
        enabled=True,
    ),
    # 0.9.2: the brine pump of a brine-to-water heat pump. Its unit is not
    # documented, so it stays generic (the reading's own unit, no
    # statistics), disabled and diagnostic as before; only the name is new.
    _define(
        HS + "/brineCircuit/pumpSpeed",
        "brine_pump_speed",
        GENERIC,
        ("Drehzahl Solepumpe", "Brine pump speed"),
    ),
    _define(
        REFRIGERANT + "/compressorActualSpeed",
        "compressor_speed",
        PERCENT,
        ("Kompressor-Istdrehzahl", "Compressor speed"),
    ),
    _define(
        "/heatSources/additionalHeater/flowTemp",
        "additional_heater_flow",
        TEMPERATURE,
        ("Vorlauftemperatur primär (TC1)", "Primary supply temperature (TC1)"),
        enabled=True,
    ),
    # Second sources of readings above: offered, but disabled.
    _define(
        REFRIGERANT + "/compressorElecPowerActual",
        "compressor_power_refrigerant",
        POWER,
        (
            "Elektrische Leistung Kompressor (Kältekreis)",
            "Compressor electric power (refrigerant circuit)",
        ),
    ),
    _define(
        "/heatSources/eHeater/powerElecActualLowResolution",
        "electric_heater_power_coarse",
        POWER,
        ("Leistung Zuheizer (grob)", "Auxiliary heater power (coarse)"),
    ),
    # Disabled: readings of a ventilation unit (P31). The units below are the
    # documented ones; a reading in another unit is not shown.
    *(
        _define(
            VENTILATION + "/" + name,
            key,
            kind,
            names,
            # The unit's run time only grows; the filter time counts down.
            counter=key == "ventilation_run_time",
        )
        for name, key, kind, names in (
            (
                "sensors/exhaustTemp",
                "ventilation_exhaust_temperature",
                TEMPERATURE,
                ("Fortlufttemperatur", "Exhaust air temperature"),
            ),
            (
                "sensors/extractTemp",
                "ventilation_extract_temperature",
                TEMPERATURE,
                ("Ablufttemperatur", "Extract air temperature"),
            ),
            (
                "sensors/outdoorTemp",
                "ventilation_outdoor_temperature",
                TEMPERATURE,
                ("Außenlufttemperatur", "Outdoor air temperature"),
            ),
            (
                "sensors/supplyTemp",
                "ventilation_supply_temperature",
                TEMPERATURE,
                ("Zulufttemperatur", "Supply air temperature"),
            ),
            (
                "sensors/internalHumidity",
                "ventilation_indoor_humidity",
                HUMIDITY,
                ("Luftfeuchte innen", "Indoor humidity"),
            ),
            (
                "sensors/externalHumidity",
                "ventilation_outdoor_humidity",
                HUMIDITY,
                ("Luftfeuchte außen", "Outdoor humidity"),
            ),
            (
                "maxRelativeHumidity",
                "ventilation_highest_humidity",
                HUMIDITY,
                ("Höchste relative Luftfeuchte", "Highest relative humidity"),
            ),
            (
                "sensors/internalAirQuality",
                "ventilation_indoor_air_quality",
                CONCENTRATION,
                ("Luftqualität innen", "Indoor air quality"),
            ),
            (
                "sensors/externalAirQuality",
                "ventilation_outdoor_air_quality",
                CONCENTRATION,
                ("Luftqualität außen", "Outdoor air quality"),
            ),
            (
                "maxIndoorAirQuality",
                "ventilation_highest_air_quality",
                CONCENTRATION,
                ("Höchster Luftqualitätswert innen", "Highest indoor air quality"),
            ),
            (
                "exhaustFanPower",
                "ventilation_exhaust_fan_power",
                PERCENT,
                ("Leistung Abluftventilator", "Exhaust fan power"),
            ),
            (
                "supplyFanPower",
                "ventilation_supply_fan_power",
                PERCENT,
                ("Leistung Zuluftventilator", "Supply fan power"),
            ),
            (
                "exhaustFanSpeed",
                "ventilation_exhaust_fan_speed",
                ROTATION,
                ("Drehzahl Abluftventilator", "Exhaust fan speed"),
            ),
            (
                # The documented unit of this reading is malformed.
                "sensors/supplyFanRotation",
                "ventilation_supply_fan_speed",
                READING,
                ("Drehzahl Zuluftventilator", "Supply fan speed"),
            ),
            (
                "summerBypass/flapPower",
                "ventilation_bypass_flap",
                PERCENT,
                ("Sommer-Bypass Klappe", "Summer bypass flap"),
            ),
            (
                "elAuxHeaterPower",
                "ventilation_aux_heater_power",
                PERCENT,
                ("Leistung Zusatzheizregister", "Auxiliary heater power"),
            ),
            (
                "electricalAuxHeaterPower",
                "ventilation_aux_heater_power_alternative",
                PERCENT,
                (
                    "Leistung Zusatzheizregister (zweite Angabe)",
                    "Auxiliary heater power (second reading)",
                ),
            ),
            (
                "applianceRunTime",
                "ventilation_run_time",
                DURATION,
                ("Betriebszeit Lüftungsgerät", "Ventilation unit run time"),
            ),
            (
                "filter/remainingTime",
                "ventilation_filter_remaining",
                DURATION,
                ("Filter-Restlaufzeit", "Filter remaining time"),
            ),
        )
    ),
    _define(
        VENTILATION + "/exhaustFanLevel",
        "ventilation_exhaust_fan_level",
        STATE,
        ("Abluft-Lüfterstufe", "Exhaust fan level"),
        translation_key="ventilation_fan_level",
        options=("off", "min", "red", "nom", "max", "dem"),
    ),
    # Generic and disabled: meaning not documented in detail.
    _define(
        r"/heatSources/externalInputs/input(\d+)/state",
        "external_input",
        GENERIC,
        ("Externer Eingang {}", "External input {}"),
    ),
    # C10-b: before the generic signals, so these get their meaning.
    *HYBRID_SIGNALS,
    # C7: reviewed signals of the controller.
    *CONTROLLER_SIGNALS,
    # G2: the same signals of further circuits and heat pumps.
    *NUMBERED_SIGNALS,
    # C7-6: which heating circuit a room controller is assigned to.
    _define(
        "/devices/uhc/assignedTo",
        "room_controller_assignment",
        GENERIC,
        ("Zuordnung Raumregler", "Room controller assignment"),
    ),
    _define(r"/signals/(.+)", "signal", GENERIC, ("Signal {}", "Signal {}")),
)


DEVICE = r"/devices/[^/]+"
# G2: documented readings named after the specification instead of their
# path ("Mixer Position", "Rf Error Cause" before). They stay documented
# readings without a reviewed entry (``definition_for`` gives None): a cloud
# resource of the same path keeps its own entity, as before. The cloud names
# such a resource alike (``resource_catalog.resource_name``); where the cloud
# had a name of its own before, the name here is that one ("Power Guard" and
# "Smart Function" are product names in every language). Only name, form
# and default activation are given: temperatures, pressures, flows and
# operating states enabled, second sources and radio details disabled. Their
# units are not established on a real system, so a number in another or no
# unit is shown as before (``tolerant_unit``).
NAMED_SPEC_READINGS: tuple[LocalOnlyDefinition, ...] = (
    *(
        _define(pattern, key, kind, names, enabled=True, tolerant_unit=True)
        for pattern, key, kind, names in (
            (
                r"/heatingCircuits/hc\d+/mixerPosition",
                "mixer_position",
                PERCENT,
                ("Mischerstellung", "Mixer position"),
            ),
            (
                "/heatSources/sensors/evaporatorTemp_tl1",
                "collector_air_temperature",
                TEMPERATURE,
                ("Lufttemperatur Verdampfer (TL1)", "Evaporator air temperature (TL1)"),
            ),
            (
                HS + "/brineCircuit/pressure",
                "brine_pressure",
                PRESSURE,
                ("Soledruck", "Brine pressure"),
            ),
            (
                HS + "/brineCircuit/volumeFlow",
                "brine_flow",
                FLOW,
                ("Volumenstrom Sole", "Brine flow rate"),
            ),
            (
                HS + "/safetyBoard/status",
                "safety_board_status",
                GENERIC,
                ("Status Sicherheitsplatine", "Safety board status"),
            ),
            # Free text without declared states (``allowedValues: []``).
            (
                "/heatSources/fallbackOperation/status",
                "fallback_operation",
                TEXT,
                ("Ersatzbetrieb", "Fallback operation"),
            ),
        )
    ),
    # C3: very likely the same temperatures as enabled entities (the hot
    # water temperature, the return temperature of the heat source), so
    # disabled like the other second sources (cylinder temperature TW1).
    *(
        _define(pattern, key, TEMPERATURE, names, tolerant_unit=True)
        for pattern, key, names in (
            (
                "/heatSources/dhw/cylinderUpperTemp",
                "cylinder_temperature_top",
                ("Speichertemperatur oben", "Cylinder temperature top"),
            ),
            (
                HS + "/returnFlowTemp",
                "heat_source_return_temperature",
                ("Rücklauftemperatur Wärmeerzeuger", "Heat source return temperature"),
            ),
        )
    ),
    # Enabled diagnostic entities: smart function and power guard as before;
    # the radio connection of each radio device is newly enabled (disabled
    # in 0.9.4).
    *(
        _define(pattern, key, GENERIC, names, enabled=True, diagnostic_entity=True)
        for pattern, key, names in (
            (
                DEVICE + "/rfConnectionStatus",
                "radio_connection",
                ("Funkverbindung", "Radio connection"),
            ),
            (
                "/heatSources/smartFunction/active",
                "smart_function_active",
                ("Smart Function aktiv", "Smart Function active"),
            ),
            (
                "/system/powerGuard/active",
                "power_guard_active",
                ("Power Guard aktiv", "Power Guard active"),
            ),
        )
    ),
    *(
        _define(pattern, key, kind, names, diagnostic_entity=True, tolerant_unit=True)
        for pattern, key, kind, names in (
            (
                "/heatSources/numberOfRefrigerantCircuitsOnline",
                "refrigerant_circuits_online",
                GENERIC,
                ("Kältekreise verbunden", "Refrigerant circuits online"),
            ),
            (
                DEVICE + "/rfErrorCause",
                "radio_error",
                GENERIC,
                ("Funkfehler", "Radio error"),
            ),
            (
                DEVICE + "/rfPairedStatus",
                "radio_pairing",
                GENERIC,
                ("Funkkopplung", "Radio pairing"),
            ),
            (
                DEVICE + "/signalIcon",
                "radio_signal_level",
                GENERIC,
                ("Funksignal (Stufe)", "Radio signal level"),
            ),
            (
                DEVICE + "/rfTimeofConnectionLost",
                "radio_connection_lost",
                TEXT,
                ("Funkverbindung unterbrochen seit", "RF connection lost since"),
            ),
            (
                DEVICE + "/versionFirmware",
                "device_firmware",
                TEXT,
                ("Firmwareversion", "Firmware version"),
            ),
            (
                "/devices/rhc/assignedTo",
                "rhc_assignment",
                GENERIC,
                ("Zuordnung Raumregler (RHC)", "Room controller assignment (RHC)"),
            ),
            # Second sources: the external input of the cooling block (also
            # ``/system/powerConstraints/externalInputs/coolingBlock/status``).
            (
                "/heatSources/externalInputs/status/coolingBlock",
                "cooling_block_input",
                GENERIC,
                ("Kühlsperre (Eingangsstatus)", "Cooling block (input status)"),
            ),
        )
    ),
    # v16: the progress of the gateway's data processing and whether the
    # gateway has the time from the internet (the cloud refuses the latter).
    # Disabled diagnostic entities, only where the gateway answers.
    _define(
        "/gateway/dataProcessing/progress",
        "data_processing_progress",
        PERCENT,
        ("Fortschritt Datenverarbeitung", "Data processing progress"),
        diagnostic_entity=True,
    ),
    _define(
        "/gateway/internetTimeStatus",
        "internet_time_status",
        STATE,
        ("Status Internetzeit", "Internet time status"),
        translation_key="internet_time_status",
        options=("not_available", "available"),
        diagnostic_entity=True,
    ),
    # Valve actuators of radio devices: disabled, like the other device
    # details.
    *(
        _define(DEVICE + "/" + name, key, PERCENT, names, tolerant_unit=True)
        for name, key, names in (
            ("actuatorModulation", "valve_opening", ("Ventilöffnung", "Valve opening")),
            (
                "actuatorPower",
                "actuator_power",
                ("Stellantrieb-Leistung", "Actuator power"),
            ),
        )
    ),
)


# FX6: the documented readings the cloud named alike before (as a reading of
# its gap list, or by its own name tables); the cloud names the others after
# the specification since then too (``resource_catalog.resource_name``), and
# only their cloud sensors keep the entity ID of their name of before (N15).
CLOUD_NAMED_ALIKE_BEFORE: Final = frozenset(
    {
        "fallback_operation",
        "smart_function_active",
        "power_guard_active",
        "radio_connection_lost",
        "device_firmware",
    }
)


def _named_otherwise_in(path: Path) -> Mapping[str, frozenset[str]]:
    """The data file of the readings the cloud named otherwise in 0.9.3 and
    0.9.4 in some languages: key -> language codes."""
    data = json.loads(path.read_text(encoding="utf-8"))
    return MappingProxyType({key: frozenset(codes) for key, codes in data.items()})


# The languages in which the cloud named one of them otherwise in 0.9.3 and
# 0.9.4: Croatian translated the product name ("Zaštita od preopterećenja
# aktivna", "Power Guard aktivan" now). There its cloud sensor keeps the entity
# ID of that name, as the renamed ones. The languages are data
# (``cloud_names_before.json``), so a language needs no code; read once
# when the integration is imported, outside the event loop.
_CLOUD_NAMED_OTHERWISE_IN: Final = _named_otherwise_in(
    Path(__file__).with_name("cloud_names_before.json")
)


def cloud_named_alike_before(key: str, language: object) -> bool:
    """FX6 (N15): the cloud named the documented reading alike in 0.9.3 and
    0.9.4 in this language."""
    return key in CLOUD_NAMED_ALIKE_BEFORE and language_code(
        language
    ) not in _CLOUD_NAMED_OTHERWISE_IN.get(key, frozenset())


# G2 (N15): the signals named after 0.9.4. With the numbered signals and the
# named documented readings they keep the entity ID of their earlier name
# ("Signal …", or the name from the path), see ``entity_id_names``.
_NAMED_AFTER_094_KEYS = frozenset(
    {
        "circuit_1_dew_point",
        "circuit_1_second_remote_room_temperature",
        "circuit_1_second_remote_humidity",
        "circuit_1_second_remote_dew_point",
        "circuit_1_mixing_module_supply",
        "circuit_1_mixer_position_signal",
        "circuit_1_mixing_module_pump_request_signal",
        "siphon_fill_active_signal",
    }
    | {definition.key for definition in NUMBERED_SIGNALS}
)


def keeps_earlier_activation(definition: LocalOnlyDefinition) -> bool:
    """G2 (M1): a signal named after 0.9.4 keeps the activation of its entry.

    0.9.4 registered these signals as disabled generic ones; their enabled
    default applies to a new entity only and never enables an existing one.
    """
    return definition.key in _NAMED_AFTER_094_KEYS


def named_after_094(path: str) -> bool:
    """G2 (N15): a local-only reading that got its name after 0.9.4.

    B2: also every reading of heat source 2 or a further one, now always in
    the group "Heat pump N" ("Heat generator N" before while the type was not
    read): its new group name never moves its entity ID.
    """
    if named_spec(path) is not None or _FURTHER_HEAT_SOURCE.fullmatch(path):
        return True
    definition = definition_for(path)
    return definition is not None and definition.key in _NAMED_AFTER_094_KEYS


@lru_cache(maxsize=1024)
def named_spec(path: str) -> LocalOnlyDefinition | None:
    """G2: the name and form of a documented reading without a reviewed entry."""
    return next(
        (item for item in NAMED_SPEC_READINGS if item.pattern.fullmatch(path)), None
    )


# Option sets with translated state texts (C7-2).
_MAP_TRANSLATIONS = {
    frozenset({"heating", "idle", "cooling"}): "signal_season_mode",
    frozenset({"idle", "heat", "cool"}): "signal_heat_cool",
    frozenset({"idle", "planned", "active"}): "signal_holiday_slot",
    frozenset({"true", "false"}): "signal_true_false",
    frozenset({"off", "on"}): "on_off_state",
}
# State texts of named gateway states, by signal path: the EEBus status
# and commissioning of the gateway and the start-up check of the heat pump,
# as the reference gateway (firmware 15.00.01) declares them. Only the texts
# change: the entity keeps its name, unique ID and entity ID, and a state
# without a text of its own is shown as the gateway reports it.
_PATH_TRANSLATIONS = {
    "/signals/GWEEBUS.Status": "signal_eebus_status",
    "/signals/GWEEBUS.CommissioningStatus": "signal_eebus_commissioning",
    "/signals/SRC.CUHP.StartUpCheck": "signal_startup_check",
    # 0.9.2: the hot water holiday mode; its texts follow the state names.
    "/signals/SC.DHW1.HolidayModeNew": "signal_dhw_holiday_mode",
}
_TRUE_FALSE = frozenset({"true", "false"})
_MARKER_STATE = re.compile(
    r"(?:^|_)(?:na|open|short|invalid\d*|overflow|underflow|low_?flow|error)(?:_|$)"
)


# Generic controller signals: the catch-all and the named ones.
_SIGNAL_KEYS = frozenset(
    {"signal"}
    | {
        definition.key
        for definition in (*CONTROLLER_SIGNALS, *NUMBERED_SIGNALS)
        if definition.kind == GENERIC and definition.key.endswith("_signal")
    }
)

# Definitions without a reviewed meaning of their own (C7): their entities
# are diagnostic, whatever form the answer gives them.
_UNREVIEWED_KEYS = (
    frozenset({"spec", "external_input", "room_controller_assignment"}) | _SIGNAL_KEYS
)


def diagnostic(definition: LocalOnlyDefinition) -> bool:
    """C7: an unreviewed reading is a diagnostic entity."""
    return (
        definition.diagnostic_entity
        or definition.kind == GENERIC
        or definition.key in _UNREVIEWED_KEYS
    )


def static_unit(
    definition: LocalOnlyDefinition,
) -> tuple[str | None, SensorDeviceClass | None]:
    """C7: the unit and class a definition has without a reading, if fixed."""
    if definition.default_unit is None:
        return None, None
    return unit_and_class(definition, definition.default_unit) or (None, None)


def is_marker_state(name: object) -> bool:
    """A declared state that marks an invalid reading (for example NA_OPEN)."""
    return bool(_MARKER_STATE.search(state_key(name) or ""))


# #73: the attribute of a flow reading below its sensor's measuring range.
MEASURING_RANGE = "measuring_range"
BELOW_MEASURING_RANGE = "below"
# 0.9.2: the state the device reported instead of a value, next to it.
REPORTED_STATE = "reported_state"
LOW_FLOW = "low_flow"


def below_range_attributes() -> dict[str, str]:
    """The attributes of a flow reading below its sensor's measuring range."""
    return {MEASURING_RANGE: BELOW_MEASURING_RANGE, REPORTED_STATE: LOW_FLOW}


_LOW_FLOW_STATE = re.compile(r"(?:^|_)low_?flow(?:_|$)")


def below_measuring_range(observation: Observation) -> bool:
    """#73: the reading is the declared low-flow state ("lowflow",
    "LOW_FLOW"): the flow is too low for the sensor to measure, not zero."""
    return any(
        _LOW_FLOW_STATE.search(state_key(name) or "") for name in observation.matched
    )


# A hybrid system and its volume flows. Whether a hybrid gateway reports its
# volume flows in other steps is not established, so they are never
# rescaled: the diagnostics only tell that a hybrid system was detected and
# that its volume flows are unverified.
HYBRID_MANAGER_SIGNALS = "/signals/HYBMAN."
_HYBRID_RESOURCES = "/heatSources/hybrid/"
_OUTDOOR_STATUS = "/heatSources/hybrid/outdoorStatus"
_SYSTEM_TYPE_PATH = "/system/type"
_HEAT_SOURCE_TYPE = re.compile(r"/heatSources(?:/hs[^/]+)?/type")
# The type of the first heat source: only it decides on the outdoor status.
_FIRST_HEAT_SOURCE_TYPES = ("/heatSources/hs1/type", "/heatSources/type")
_NOT_LETTER = re.compile(r"[^a-z]")


# Evidence of the plant model (``plant_detection``) that also marks a hybrid
# system: a hybrid manager at the hybrid place under its fixed rule, and a
# heat pump type next to a boiler type. Both only add to the evidence above.
PLANT_HYBRID_EVIDENCE: Final = (
    "hybrid_manager_component",
    "heat_source_types_combined",
)


def hybrid_evidence(
    readings: Iterable[tuple[str, object]], plant_evidence: Iterable[str] = ()
) -> tuple[str, ...]:
    """Why a system counts as a hybrid system, as fixed codes (sorted).

    Evidence is a hybrid manager's signal, a resource of the hybrid control
    or a system or heat source type that names a hybrid system; never a
    product name or a guess from other readings. ``readings`` are paths
    with their current value (``None`` without one). ``plant_evidence`` is
    the evidence of the plant model's result; of it only the codes of
    ``PLANT_HYBRID_EVIDENCE`` count, and they only add to the rest.
    """
    found: set[str] = {code for code in plant_evidence if code in PLANT_HYBRID_EVIDENCE}
    for path, value in readings:
        if path.startswith(HYBRID_MANAGER_SIGNALS):
            found.add("hybrid_manager_signals")
        elif path.startswith(_HYBRID_RESOURCES):
            found.add("hybrid_resources")
        elif path == _SYSTEM_TYPE_PATH and _hybrid_type(value):
            found.add("system_type")
        elif _HEAT_SOURCE_TYPE.fullmatch(path) and _hybrid_type(value):
            found.add("heat_source_type")
    return tuple(sorted(found))


def hybrid_detected_from(
    readings: Iterable[tuple[str, object]], plant_evidence: Iterable[str] = ()
) -> bool:
    """Whether the readings show a hybrid system: any hybrid evidence, unless
    the first heat source (``hs1`` or ``/heatSources/type``) reports a boiler
    type with the outdoor status ``NOT_CONNECTED`` of the hybrid control
    (such a plant is never a hybrid system)."""
    found = tuple(readings)
    if not hybrid_evidence(found, plant_evidence):
        return False
    return not outdoor_unit_disconnected(
        next((value for path, value in found if path == _OUTDOOR_STATUS), None),
        (value for path, value in found if path in _FIRST_HEAT_SOURCE_TYPES),
    )


def hybrid_path_counts(path: str) -> bool:
    """Whether the hybrid evidence can find anything for this path.

    Only the paths of a hybrid manager, the hybrid control and the system or
    heat source type count; every other path is without effect.
    """
    return (
        path.startswith(HYBRID_MANAGER_SIGNALS)
        or path.startswith(_HYBRID_RESOURCES)
        or path == _SYSTEM_TYPE_PATH
        or _HEAT_SOURCE_TYPE.fullmatch(path) is not None
    )


def hybrid_path_needs_value(path: str) -> bool:
    """Whether the hybrid evidence looks at the value of this path (the
    types and the outdoor status do; the other paths count by their name
    alone)."""
    return path == _OUTDOOR_STATUS or not (
        path.startswith(HYBRID_MANAGER_SIGNALS) or path.startswith(_HYBRID_RESOURCES)
    )


def _hybrid_type(value: object) -> bool:
    """A type that names a hybrid system; ``eHybrid`` is a heat pump with an
    additional heater, not a hybrid system."""
    if not isinstance(value, str):
        return False
    text = _NOT_LETTER.sub("", value.casefold())
    return text == "hybman" or ("hybrid" in text and text != "ehybrid")


def volume_flow_path(path: str) -> bool:
    """A volume flow reading (not a low-flow flag such as ``…VolumeFlowLow``)."""
    return path.rsplit("/", 1)[-1].casefold().endswith("volumeflow")


# G2: the hot water holiday mode of every hot water circuit has its texts.
_DHW_NUMBER = re.compile(r"(?<=^/signals/SC\.)DHW\d+(?=\.)")


def _state_translation(path: object, keys: tuple[str, ...]) -> str | None:
    """The state texts of a generic state: by its path, else by its states."""
    if isinstance(path, str) and (
        (key := _PATH_TRANSLATIONS.get(_DHW_NUMBER.sub("DHW1", path))) is not None
    ):
        return key
    return _MAP_TRANSLATIONS.get(frozenset(keys))


def generic_form(
    definition: LocalOnlyDefinition, observation: object
) -> LocalOnlyDefinition | None:
    """C7: the form of a reading without a reviewed meaning.

    Every reading becomes an entity (disabled): text with declared values is
    a state, text true/false an on/off state, other text a text entity
    (G2, decision 3 B: disabled and diagnostic, shown as reported; private
    paths and identifier names never get here). A number with a state map
    of real names and no unit is a state; with a unit it stays a number,
    whose marker states (for example NA_OPEN) show no value.
    """
    if definition.flag_only:
        # An on/off state in every form: a value other than true/false,
        # on/off or 1/0 shows unknown, never a number or a temperature.
        return replace(
            definition,
            kind=FLAG,
            options=_FLAG_OPTIONS,
            translation_key=definition.translation_key or "on_off_state",
        )
    data = getattr(observation, "data", None)
    path = getattr(getattr(observation, "request", None), "path", None)
    if getattr(observation, "type", None) == "stringValue":
        declared = _declared(getattr(data, "allowed_values", ()))
        if declared and not _TRUE_FALSE.issuperset(declared):
            return replace(
                definition,
                kind=STATE,
                options=declared,
                translation_key=_state_translation(path, declared),
            )
        if declared or state_key(getattr(data, "value", None)) in _TRUE_FALSE:
            # O107: declared or answered true/false is an on/off state; a
            # named second source keeps its own state texts.
            return replace(
                definition,
                kind=FLAG,
                options=_FLAG_OPTIONS,
                translation_key=definition.translation_key or "on_off_state",
            )
        return as_text(definition)
    names = tuple(getattr(state, "name", "") for state in getattr(data, "states", ()))
    if (
        names
        and canonical_unit(getattr(data, "unit", None)) is None
        and not all(is_marker_state(name) for name in names)
    ):
        keys = _declared(names)
        if keys and _TRUE_FALSE.issuperset(keys):
            # O107: a TRUE/FALSE map is an on/off state, as a text answer is.
            return replace(
                definition,
                kind=FLAG,
                options=_FLAG_OPTIONS,
                translation_key=definition.translation_key or "on_off_state",
            )
        return replace(
            definition,
            kind=STATE,
            options=keys,
            translation_key=_state_translation(path, keys),
        )
    if definition.translation_key is not None:
        # State texts belong to the on/off form only, never to a number.
        return replace(definition, translation_key=None)
    return definition


def for_reading(
    definition: LocalOnlyDefinition,
    observation: object,
    *,
    registered: str | None = None,
) -> LocalOnlyDefinition | None:
    """C10-b: the form of a hybrid manager signal, or None while undecided.

    A signal that is either a temperature or an on/off state keeps the form
    its registered entity has (``registered``: ``TEMPERATURE`` or ``FLAG``),
    so a restart never switches it. Otherwise only decisive evidence
    decides: a temperature unit means the temperature, a text answer or a
    state map with other than error-marker states the on/off form. An error
    marker or a unitless 0/1 decides nothing; until evidence arrives no
    entity is created.

    A text answer of any other hybrid signal behaves like a generic text
    signal: a state with its declared values, or no entity. The smart grid
    mode also accepts the SG-Ready names as text.
    """
    data = getattr(observation, "data", None)
    text = getattr(observation, "type", None) == "stringValue"
    alternate = definition.alternate
    if alternate is not None:
        if registered == FLAG:
            return alternate
        if registered == TEMPERATURE:
            return definition
        if canonical_unit(getattr(data, "unit", None)) in ("°C", "K"):
            return definition
        names = {getattr(state, "name", None) for state in getattr(data, "states", ())}
        if text or names - ERROR_MARKERS - {None}:
            return alternate
        return None
    if definition.kind == GENERIC:
        return generic_form(definition, observation)
    if not definition.unverified or not text or definition.kind == FLAG:
        return definition
    value = getattr(data, "value", None)
    if definition.kind == MODE and state_key(value) in _SMART_GRID_NAMES:
        return definition
    declared = _declared(getattr(data, "allowed_values", ()))
    if not declared:
        return as_text(definition)  # like a generic text signal (G2)
    return replace(definition, kind=STATE, options=declared, translation_key=None)


def as_text(definition: LocalOnlyDefinition) -> LocalOnlyDefinition:
    """G2 (decision 3 B): a reading answered as free text, shown as reported in
    a disabled diagnostic entity."""
    return replace(
        definition,
        kind=TEXT,
        enabled=False,
        options=(),
        translation_key=None,
        alternate=None,
        diagnostic_entity=True,
    )


# Readings ask for the same few hundred paths again and again; the catalog is
# fixed, so the scan is cached (like the pair catalog).
@lru_cache(maxsize=4096)
def definition_for(path: str) -> LocalOnlyDefinition | None:
    """The local-only definition of a path, or None (also for identifiers)."""
    for definition in CATALOG:
        if (match := definition.pattern.fullmatch(path)) is None:
            continue
        if definition.key == "signal" and (
            "/" in match.group(1) or identifier_name(match.group(1))
        ):
            return None
        return definition
    return None


def identifier_name(name: str) -> bool:
    """A reading name that denotes an identifier, address or secret."""
    from .resource_catalog import identifier_name as shared

    return shared(name)


def entity_name(definition: LocalOnlyDefinition, path: str, language: str) -> str:
    if definition.key == "spec":
        # A documented reading is named like its cloud resource, including
        # names composed from several parts.
        from .resource_catalog import resource_name

        return resource_name(path, language=language)
    match = definition.pattern.fullmatch(path)
    name = localize(language, *definition.names)
    detail = match.group(1) if match is not None and match.groups() else ""
    return name.format(detail) if "{}" in name else name


def unit_and_class(
    definition: LocalOnlyDefinition, unit: str | None
) -> tuple[str | None, SensorDeviceClass | None] | None:
    """Home Assistant unit and device class of a reading, None if it does not fit."""
    if definition.kind in ENUM_KINDS:
        return None, SensorDeviceClass.ENUM
    if definition.kind == TEXT:
        return None, None
    canonical = canonical_unit(unit)
    if definition.unverified:
        # C10-b: the gateway's own unit decides; the expected one only
        # stands in while the answer declares none.
        if canonical is None:
            canonical = definition.default_unit
        if canonical is None:
            return None, None
        if (mapped := _UNITS.get(canonical)) is None:
            return canonical, None
        if definition.kind == READING:
            return mapped[0], None
        return mapped
    if definition.kind == READING:
        # Without an established unit: keep only a known unit, never a class.
        known = _UNITS.get(canonical) if canonical is not None else None
        return (known[0] if known is not None else None), None
    generic = definition.kind == GENERIC or definition.tolerant_unit
    if canonical is None:
        return (None, None) if generic else None
    mapped = _UNITS.get(canonical)
    if mapped is None:
        # A unit the integration does not map is kept as reported for generic
        # signals only (a unit the decoder does not know is never shown, C7).
        return (canonical, None) if generic else None
    if definition.kind == GENERIC and canonical == "K":
        # A generic kelvin value is usually a difference, not a temperature.
        return "K", None
    fitting = _fitting_unit(definition, mapped)
    if fitting is None and definition.tolerant_unit:
        # G2 (m18): another quantity than expected; the number with its unit
        # as before, without a device class.
        return mapped[0], None
    return fitting


# The reported spelling of each unit as Home Assistant shows it: a unit is
# stored as shown ("L/h"), a gateway reports it as "l/h" (8C-c).
_REPORTED_UNITS: Mapping[str, str] = MappingProxyType(
    {str(shown): reported for reported, (shown, _) in _UNITS.items()}
)


def stored_unit_and_class(
    definition: LocalOnlyDefinition, unit: str
) -> tuple[str | None, SensorDeviceClass | None] | None:
    """unit_and_class of a unit stored as Home Assistant showed it (8C-c)."""
    return unit_and_class(definition, _REPORTED_UNITS.get(unit, unit))


def _fitting_unit(
    definition: LocalOnlyDefinition,
    mapped: tuple[str, SensorDeviceClass | None],
) -> tuple[str | None, SensorDeviceClass | None] | None:
    """The mapped unit and class if they fit the kind of the definition."""
    if definition.kind == PERCENT:
        return mapped if mapped[0] == PERCENTAGE else None
    if definition.kind == HUMIDITY:
        return (
            (PERCENTAGE, SensorDeviceClass.HUMIDITY)
            if mapped[0] == PERCENTAGE
            else None
        )
    if definition.kind in _KIND_UNITS:
        return mapped if mapped[0] == _KIND_UNITS[definition.kind] else None
    if definition.kind in _KIND_CLASSES:
        return mapped if mapped[1] is _KIND_CLASSES[definition.kind] else None
    return mapped


# Units of a generic signal that make it a measurement (#80); run and
# remaining times stay without statistics, like the reviewed ones.
_MEASUREMENT_UNITS = frozenset(
    unit
    for unit, device_class in _UNITS.values()
    if device_class is not SensorDeviceClass.DURATION
)


def state_class(
    definition: LocalOnlyDefinition, unit: str | None = None
) -> SensorStateClass | None:
    """Statistics for measurements: reviewed ones, and controller signals
    whose reading has the unit of a measurement (``unit``, as Home Assistant
    shows it). States, text, times and other generic readings get none.

    A cumulative run time (``counter``) is a growing total, like the
    cloud's working times; remaining times and timers get no statistics.
    """
    if definition.counter and definition.kind == DURATION:
        return SensorStateClass.TOTAL_INCREASING
    # Remaining times and timers are no measurements: no statistics.
    if definition.kind in (
        TEMPERATURE,
        POWER,
        FLOW,
        PERCENT,
        HUMIDITY,
        ROTATION,
        CONCENTRATION,
        PRESSURE,
    ):
        return SensorStateClass.MEASUREMENT
    if (
        definition.kind == GENERIC
        and definition.key in _SIGNAL_KEYS
        and unit in _MEASUREMENT_UNITS
    ):
        return SensorStateClass.MEASUREMENT
    return None


def state_options(
    definition: LocalOnlyDefinition, observation: Observation | None
) -> tuple[str, ...]:
    """C5: the reviewed states, then those the device declares (bounded)."""
    if definition.kind == FLAG:
        return definition.options
    declared = _declared(observation.declared if observation is not None else ())
    if definition.kind == STATE and observation is not None:
        declared = (*declared, *_declared(observation.state_names))
    if definition.reported_states and observation is not None:
        declared = _declared(
            (
                *observation.declared,
                *observation.state_names,
                *_reported(observation),
            ),
            camel=True,
        )
    if definition.kind == MODE:
        names = _declared(observation.state_names if observation is not None else ())
        declared = tuple(_SMART_GRID_NAMES.get(name, name) for name in names)
    return tuple(dict.fromkeys((*definition.options, *declared)))[:_MAX_STATES]


def state_key(value: object) -> str | None:
    """C5: a state as an option key: casefolded, other characters as one
    ``_``, bounded; None when nothing usable remains."""
    if not isinstance(value, str):
        return None
    return _state_key(value)


_NOT_KEY = re.compile(r"[^a-z0-9_]+")
_REPEATED_UNDERSCORE = re.compile(r"_+")


@lru_cache(maxsize=4096)
def _state_key(value: str) -> str | None:
    if not value.isprintable():
        return None
    key = _NOT_KEY.sub("_", value.casefold())
    key = _REPEATED_UNDERSCORE.sub("_", key).strip("_")
    return key if 0 < len(key) <= _MAX_STATE_LENGTH else None


def _declared(values: Iterable[object], *, camel: bool = False) -> tuple[str, ...]:
    """C5: declared states as option keys, deduplicated and bounded."""
    keys = (state_key(_camel_words(item) if camel else item) for item in values)
    return tuple(dict.fromkeys(key for key in keys if key is not None))[:_MAX_STATES]


_CAMEL_BOUNDARY = re.compile(r"(?<=[a-z0-9])(?=[A-Z])")


def _camel_words(value: object) -> object:
    """``powerGuard`` as ``power_Guard`` (a state key then casefolds it)."""
    return _CAMEL_BOUNDARY.sub("_", value) if isinstance(value, str) else value


def _definition_state_key(definition: LocalOnlyDefinition, value: object) -> str | None:
    """The state key of a value, camel case words joined for a definition
    that shows its states as reported."""
    return state_key(_camel_words(value) if definition.reported_states else value)


def _reported(observation: Observation) -> tuple[str, ...]:
    """The current text of a valid reading, as a state of its own."""
    value = observation.value
    if (
        observation.status is ValueStatus.VALID
        and not observation.parts
        and isinstance(value, str)
    ):
        return (value,)
    return ()


def flag_state(value: object) -> str | None:
    """on/off of a true/false, on/off or 1/0 value; None for anything else."""
    return _flag(value)


def _flag_of(definition: LocalOnlyDefinition, value: object) -> str | None:
    """on/off of a value; a declared "on" state of the definition is on."""
    if definition.on_states and state_key(value) in definition.on_states:
        return "on"
    return _flag(value)


def _flag(value: object) -> str | None:
    if isinstance(value, bool):
        return "on" if value else "off"
    if isinstance(value, float):
        value = Decimal(value) if math.isfinite(value) else None
    if (
        isinstance(value, Decimal)
        and value.is_finite()
        and value == value.to_integral()
    ):
        # A float answer 1.0/0.0 means the same as 1/0 (D12); 0.5 stays None.
        value = int(value)
    raw = str(value) if isinstance(value, str | int | Decimal) else ""
    text = state_key(raw) or ""
    if text in ("true", "on", "1", "active", "yes"):
        return "on"
    if text in ("false", "off", "0", "inactive", "no"):
        return "off"
    return None


def _smart_grid(observation: Observation) -> str | None:
    """C10-b: the gateway's declared state if it has a state map, else 0..4.

    Without a state map 0 means not used and 1..4 the SG-Ready modes, like
    the controller's own declaration (LOE-3, not verified without a map).
    """
    if observation.state_names:
        if not observation.matched:
            return None
        name = state_key(observation.matched[0])
        return _SMART_GRID_NAMES.get(name, name) if name is not None else None
    value = observation.value
    if isinstance(value, str):
        # Text: only the SG-Ready names are a mode.
        return _SMART_GRID_NAMES.get(state_key(value) or "")
    if (
        observation.status is ValueStatus.VALID
        and isinstance(value, int | Decimal)
        and not isinstance(value, bool)
        and value == int(value)
        and 0 <= int(value) < len(_SMART_GRID_NUMBERS)
    ):
        return _SMART_GRID_NUMBERS[int(value)]
    return None


def native_value(
    definition: LocalOnlyDefinition, observation: Observation
) -> int | float | str | None:
    """The shown value; None for device states, markers and other shapes."""
    if definition.kind == MODE:
        # Shown only within the options, so a state is never outside them.
        mode = _smart_grid(observation)
        return mode if mode in state_options(definition, observation) else None
    if definition.kind == FLAG and observation.matched:
        # A declared state of an on/off signal.
        return _flag_of(definition, observation.matched[0])
    if definition.kind == STATE and observation.matched:
        # C7-2: a declared state, shown by its name.
        key = _definition_state_key(definition, observation.matched[0])
        return key if key in state_options(definition, observation) else None
    if observation.status is ValueStatus.UNKNOWN_UNIT and (
        definition.kind == GENERIC or definition.tolerant_unit
    ):
        pass  # C7, G2 (m18): the number is shown; its unknown unit never is
    elif observation.status is not ValueStatus.VALID or observation.parts:
        return None
    value: Any = observation.value
    if definition.kind == TEXT:
        return shown_text(value)
    if isinstance(value, bool) or value is None:
        return None
    if definition.kind == STATE:
        key = _definition_state_key(definition, value)
        return key if key in state_options(definition, observation) else None
    if definition.kind == FLAG:
        return _flag_of(definition, value)
    # Some readings report the error marker without declaring it as a state;
    # like the cloud readings, never show it as a value.
    if (
        definition.kind in _UNDECLARED_MARKERS
        and isinstance(value, int | float | Decimal)
        and Decimal(str(value)) in _UNDECLARED_MARKERS[definition.kind]
    ):
        return None
    if isinstance(value, Decimal):
        value = (
            int(value) if observation.resource_type == "integerValue" else float(value)
        )
    if isinstance(value, int | float):
        return value
    # Text is never shown: in a reviewed measurement it is another shape, and
    # in a generic signal it could carry an identifier.
    return None


# The longest state Home Assistant keeps.
MAX_TEXT = 255


def shown_text(value: object) -> str | None:
    """G2: a text as reported, bounded; a number as its text. None for an
    empty text and for other shapes.

    FX2: the one rule of every free text (local, cloud and room controller):
    a line break or tab becomes a space; control characters, lone surrogates
    and other unprintable characters are removed (Home Assistant and its
    recorder refuse or log them); at most ``MAX_TEXT`` characters (Home
    Assistant shows a longer state as unknown and logs it in full).
    """
    if isinstance(value, bool):
        return None
    if isinstance(value, int | Decimal | float):
        return str(value)
    if not isinstance(value, str):
        return None
    if not value.isprintable():
        value = "".join(
            character if character.isprintable() else " " if character.isspace() else ""
            for character in value
        )
    text = value.strip()
    return text[:MAX_TEXT].rstrip() or None


def numeric(observation: Observation | None) -> bool:
    """A generic entry is offered only for a valid numeric reading."""
    if observation is None or observation.status is not ValueStatus.VALID:
        return False
    value = observation.value
    return isinstance(value, int | float | Decimal) and not isinstance(value, bool)
