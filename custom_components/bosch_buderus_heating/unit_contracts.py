"""Reviewed unit aliases shared by PointT measurements and controls."""

import re
from collections.abc import Iterator, Mapping

# A number is read alike whether the gateway reports it as a whole number
# (``integerValue``) or a decimal one (``floatValue``); writes keep their own
# accepted types.
NUMBER_TYPES = frozenset({"floatValue", "integerValue"})


def read_types(resource_types: frozenset[str]) -> frozenset[str]:
    """The types a reading may have: a decimal number also as a whole one."""
    if "floatValue" in resource_types:
        return resource_types | NUMBER_TYPES
    return resource_types


def _folded(unit: str) -> str:
    return unit.strip().casefold()


class _TemperatureSpellings(Mapping[str, str]):
    """The temperature spellings; Celsius and Fahrenheit in any letter case.

    "celsius", "DEGC" or " °c" can mean nothing else, so they are read like
    "Celsius", "degC" and "°C". Kelvin stays exactly "K" ("k" is a prefix).
    Iterating gives the listed spellings only.
    """

    def __init__(self, spellings: dict[str, str]) -> None:
        self._exact = spellings
        self._any_case = {
            _folded(unit): native for unit, native in spellings.items() if native != "K"
        }

    def __getitem__(self, unit: str) -> str:
        if unit in self._exact:
            return self._exact[unit]
        if isinstance(unit, str) and _folded(unit) in self._any_case:
            return self._any_case[_folded(unit)]
        raise KeyError(unit)

    def __iter__(self) -> Iterator[str]:
        return iter(self._exact)

    def __len__(self) -> int:
        return len(self._exact)


class _FoldedSpellings[V](Mapping[str, V]):
    """X91: units whose spellings differ only in letter case or surrounding
    spaces ("kwh", "KWH", "kWh ", "Bar"), read like the listed spelling.

    Only the listed spellings are folded; a scale prefix that changes its
    meaning with the letter case (milli "m" against mega "M") is never
    listed, so "mW" and "MW" stay unknown. Iterating gives the listed
    spellings only.
    """

    def __init__(self, spellings: dict[str, V]) -> None:
        self._exact = spellings
        self._any_case = {_folded(unit): value for unit, value in spellings.items()}

    def __getitem__(self, unit: str) -> V:
        if unit in self._exact:
            return self._exact[unit]
        if isinstance(unit, str) and _folded(unit) in self._any_case:
            return self._any_case[_folded(unit)]
        raise KeyError(unit)

    def __iter__(self) -> Iterator[str]:
        return iter(self._exact)

    def __len__(self) -> int:
        return len(self._exact)


TEMPERATURE_UNITS: Mapping[str, str] = _TemperatureSpellings(
    {
        # S-35: the degree sign alone is Celsius as well, the ordinal sign
        # "º" (U+00BA) as the apps read it and the degree sign "°" (U+00B0).
        **dict.fromkeys(("C", "degC", "°C", "ºC", "Celsius", "º", "°"), "°C"),
        **dict.fromkeys(("F", "degF", "°F", "ºF", "Fahrenheit"), "°F"),
        "K": "K",
    }
)
# Power in watts, in the spellings a gateway may report ("w", "Watt"), and
# in kilowatts, in any letter case ("kw", "KW").
POWER_UNITS: Mapping[str, str] = _FoldedSpellings(
    {
        **dict.fromkeys(("W", "w", "Watt"), "W"),
        "kW": "kW",
    }
)
# X91: the pressure units, in any letter case ("Bar", "MBAR", "kpa"); P98:
# also pascal written out ("Pascal", as an iCom gateway reports it).
PRESSURE_UNITS: Mapping[str, str] = _FoldedSpellings(
    {
        **{unit: unit for unit in ("bar", "mbar", "hPa", "kPa", "Pa")},
        "Pascal": "Pa",
    }
)
DURATION_UNITS = {
    **dict.fromkeys(("s", "sec", "secs", "seconds"), "s"),
    **dict.fromkeys(("m", "min", "mins", "minutes"), "min"),
    **dict.fromkeys(("h", "hour", "hours"), "h"),
    **dict.fromkeys(("d", "days"), "d"),
}
# The display contract uses this factor; kBtu is not a native HA energy unit.
# X91: in any letter case and without surrounding spaces ("kwh", "KWH").
# S-49: also the unit names written out ("KilowattHour", "WattHour").
ENERGY_UNITS: Mapping[str, tuple[str, float]] = _FoldedSpellings(
    {
        "Wh": ("Wh", 1.0),
        "wh": ("Wh", 1.0),
        "WattHour": ("Wh", 1.0),
        "kWh": ("kWh", 1.0),
        "KWh": ("kWh", 1.0),
        "KilowattHour": ("kWh", 1.0),
        "kBtu": ("kWh", 0.29307107),
    }
)
_ENERGY_SPELLINGS: Mapping[str, str] = _FoldedSpellings(
    {
        "Wh": "Wh",
        "WattHour": "Wh",
        "kWh": "kWh",
        "KilowattHour": "kWh",
        "kBtu": "kBtu",
    }
)


_SPELLINGS = {
    **TEMPERATURE_UNITS,
    **DURATION_UNITS,
    **POWER_UNITS,
    "KWh": "kWh",
    "wh": "Wh",
}


def canonical_unit(unit: str | None) -> str | None:
    """Match equivalent spellings, without treating different scales as aliases.

    Temperatures use the reviewed aliases: "C", "degC", "°C", "ºC" and the
    degree sign alone ("º", "°"; S-35) are one unit, so a schema that names
    "C" also accepts a reading reported in "°C"; Celsius and Fahrenheit
    also in any letter case ("celsius"); power, pressure and energy units as
    well ("kw", "Bar", "KWH"; X91).
    """
    if unit and unit not in _SPELLINGS:
        for spellings in (
            TEMPERATURE_UNITS,
            POWER_UNITS,
            PRESSURE_UNITS,
            _ENERGY_SPELLINGS,
        ):
            if unit in spellings:
                return spellings[unit]
    return _SPELLINGS.get(unit or "", unit)


# The price deltas of the variable tariff are temperature differences; a
# gateway may report them without a unit (#81).
_TARIFF_DELTA = re.compile(
    r"/system/variableTariff/(?:ch|dhw)/(?:highPriceDelta|lowPriceDelta)"
)


# The temperatures of an iCom gateway that are read as °C when the gateway
# reports them without a unit: measured temperatures and the current
# setpoints shown as readings, never a setting that is written.
ICOM_TEMPERATURE_PATHS = re.compile(
    r"/system/sensors/temperatures/(?:outdoor_t1|supply_t1|supply_t1_setpoint"
    r"|return|chimney)"
    # P17b (P17.2 b, i): the outdoor temperature and the extra hot water stop
    # temperature of a system on a CAN bus.
    r"|/system/sensors/outdoorTemperatures/t1"
    r"|/dhwCircuits/dhw[0-9]+/extraDhw/stopTemp"
    r"|/heatingCircuits/hc[0-9]+/(?:roomtemperature|actualSupplyTemp(?:erature)?"
    r"|currentRoomSetpoint)"
    r"|/dhwCircuits/dhw[0-9]+/(?:actualTemp|currentSetpoint)"
    r"|/heatSources/(?:actualSupplyTemperature|returnTemperature"
    r"|additionalHeater/flowTemp|hs[0-9]+/supplyFlowCondenserTemp)"
    # P69 (#157): the measured temperatures an iCom gateway answers locally.
    r"|/heatSources/(?:applianceSupplyTemperature|supplyTemperatureSetpoint)"
    r"|/system/sensors/temperatures/switch"
    r"|/system/appliance/actualSupplyTemperature"
    # P98 (#166): the supply setpoint of a circuit and two boiler temperatures.
    r"|/heatingCircuits/hc[0-9]+/supplyTemperatureSetpoint"
    r"|/heatSources/chimneyTemperature"
    r"|/system/sensors/temperatures/hotWater_t2"
)


# The measured temperatures of a room controller's zone and its next
# setpoint: without a unit they are in °C. An explicit other unit (°F) stays
# as reported. These zone paths exist only on room controllers.
RRC_ZONE_TEMPERATURE_PATHS = re.compile(
    r"/zones/zn[0-9]+/(?:temperatureActual|temperatureHeatingSetpoint|nextSetpoint)"
)


def implied_unit(path: str, unit: str | None, *, icom: bool = False) -> str | None:
    """The reported unit; a tariff price delta without one is in kelvin.

    A measured zone temperature of a room controller without a unit is in
    °C. ``icom``: on an iCom gateway a temperature of
    ``ICOM_TEMPERATURE_PATHS`` reported without a unit is in °C as well.
    """
    if unit is None or not unit.strip():
        if _TARIFF_DELTA.fullmatch(path):
            return "K"
        if RRC_ZONE_TEMPERATURE_PATHS.fullmatch(path) or (
            icom and ICOM_TEMPERATURE_PATHS.fullmatch(path)
        ):
            return "C"
    return unit


def schema_units(units: frozenset[str] | tuple[str, ...]) -> frozenset[str | None]:
    """The canonical units a schema of ``units`` accepts. A schema in Celsius
    also accepts Fahrenheit (the temperature family, never Kelvin): the
    reading is converted where it is shown or written."""
    accepted = {canonical_unit(unit) for unit in units}
    if "°C" in accepted:
        accepted.add("°F")
    return frozenset(accepted)


def energy_kwh_scale(unit: str | None) -> float | None:
    """Convert a reported energy unit without guessing an unknown spelling."""
    if (conversion := ENERGY_UNITS.get(unit or "")) is None:
        return None
    canonical, scale = conversion
    return scale / 1000 if canonical == "Wh" else scale
