"""RRC 2.0 contract of the energy view: settings, prices, goals, night tariff.

The controller keeps the settings of its energy view below ``/energy``. The
daily history next to them is never a discovered resource
(``rrc_energy_statistics`` reads it with its own budget, P39), so the
discovery skips every ``/energy/history*`` and ``/energy/export*`` path
(``is_unread_energy_entry``) except the two EcoDesign export values
``exportStatus`` and ``exportCoefficient`` (R-13): they are read like the
other leaves and shown as disabled diagnostic sensors; nothing is written
and no export is started or cancelled. The other leaves are read once per
discovery even when ``/energy`` does not name them (``optional_children``),
after every other path (``read_last``), so they never take the place of
another read; the night tariff below ``/system/energyTariff`` is probed
once that container is read. A controller without a leaf answers HTTP 500
and the path counts as missing until the next discovery. All of them are
polled with the slow group. Everything here is expected, untested on a real
installation:

- The electricity of the last 24 hours and the daily average of the last
  30 days, and the correction factor of the boiler values, are disabled
  sensors (``rrc_energy_entities``). Which device the electricity values
  measure is not known. L-02: the correction factor is also a number where
  the controller reports it writable.
- The gas unit and gas type are selections over the values the controller
  lists, the currency a selection over its list as well (sent and listed
  Base64 encoded, shown decoded); without a list it stays a sensor.
- The annual goals and the prices are numbers within the reported limits
  and on the reported step; a value off the step is refused unsent.
- The night tariff: a switch over the two values the controller lists
  (on/off or true/false), its price as a number, its start and end as
  times (whole minutes after midnight only).

Every control exists only where the controller reports the path as
writable, is disabled by default and is written like every contract
setting: read again right before the one request, then read back, never
repeated. The generic reading of each path stays a disabled diagnostic
sensor.
"""

from __future__ import annotations

import base64
import binascii
import math
import re
from collections.abc import Iterable, Mapping
from types import MappingProxyType
from typing import Final

from .hybrid_controls import PRICE_RANGE, PRICE_STEP, display_unit
from .pointt import Resource
from .pointt.models import JsonScalar
from .poll_group import PollGroup
from .rrc_contract_base import Category, RrcContract
from .rrc_contract_dhw import TIME_OF_DAY_INVALID
from .write_policies import EnumWritePolicy, NumberWritePolicy

ENERGY: Final = "/energy"
OFFSET: Final = "/energy/offset"
DAY_AVERAGE: Final = "/energy/electricity/dayAverage"
MONTH_AVERAGE: Final = "/energy/electricity/monthAverage"
CURRENCY: Final = "/energy/currency"
GAS_UNIT: Final = "/energy/gas/unit"
GAS_TYPE: Final = "/energy/gas/type"
ELECTRICITY_PRICE: Final = "/energy/electricity/price"
GAS_PRICE: Final = "/energy/gas/price"
TARIFF: Final = "/system/energyTariff"
NIGHT: Final = f"{TARIFF}/night/electricity"
NIGHT_ENABLE: Final = f"{NIGHT}/enable"
NIGHT_PRICE: Final = f"{NIGHT}/price"
NIGHT_START: Final = f"{NIGHT}/startTime"
NIGHT_END: Final = f"{NIGHT}/endTime"
# R-13: the EcoDesign export values, read only.
EXPORT_STATUS: Final = "/energy/exportStatus"
EXPORT_COEFFICIENT: Final = "/energy/exportCoefficient"
EXPORT_VALUES: Final = (EXPORT_STATUS, EXPORT_COEFFICIENT)
ANNUAL_GOALS: Final = (
    "/energy/electricity/annualGoal",
    "/energy/gas/annualGoal",
    "/energy/oil/annualGoal",
)

OFFSET_PATTERN: Final = rf"^{OFFSET}$"
DAY_AVERAGE_PATTERN: Final = rf"^{DAY_AVERAGE}$"
MONTH_AVERAGE_PATTERN: Final = rf"^{MONTH_AVERAGE}$"
CURRENCY_PATTERN: Final = rf"^{CURRENCY}$"
GAS_UNIT_PATTERN: Final = rf"^{GAS_UNIT}$"
GAS_TYPE_PATTERN: Final = rf"^{GAS_TYPE}$"
PRICE_PATTERN: Final = r"^/energy/(?:electricity|gas)/price$"
ELECTRICITY_PRICE_PATTERN: Final = rf"^{ELECTRICITY_PRICE}$"
GAS_PRICE_PATTERN: Final = rf"^{GAS_PRICE}$"
ANNUAL_GOAL_PATTERN: Final = r"^/energy/(?:electricity|gas|oil)/annualGoal$"
NIGHT_ENABLE_PATTERN: Final = rf"^{NIGHT_ENABLE}$"
NIGHT_PRICE_PATTERN: Final = rf"^{NIGHT_PRICE}$"
NIGHT_TIME_PATTERN: Final = rf"^{NIGHT}/(?:startTime|endTime)$"
NIGHT_START_PATTERN: Final = rf"^{NIGHT_START}$"
NIGHT_END_PATTERN: Final = rf"^{NIGHT_END}$"
# Every leaf of this contract below /energy and the night tariff.
ENERGY_LEAVES: Final = (
    r"^/energy/(?:offset|currency|exportStatus|exportCoefficient"
    r"|electricity/(?:dayAverage|monthAverage|price|annualGoal)"
    r"|gas/(?:price|unit|type|annualGoal)|oil/annualGoal)$"
)
NIGHT_LEAVES: Final = rf"^{NIGHT}/(?:enable|price|startTime|endTime)$"

# P39: the history and the export of the energy view are never read by the
# discovery (also ``historyEntries``, ``historyHourly`` and anything below
# them). R-13: of the export only the two values ``exportStatus`` and
# ``exportCoefficient`` themselves are read, nothing below them.
_UNREAD: Final = re.compile(r"/energy/(?:history|export)[^/]*(?:/.*)?")

# The gas units and gas types the energy view knows (wire values).
GAS_UNITS: Final = ("m3", "MBtu", "kWh", "L")
GAS_TYPES: Final = ("natural", "lpg")
# The two values of the night tariff switch, as (on, off) in lower case.
NIGHT_SWITCH_PAIRS: Final = (("on", "off"), ("true", "false"))
# The minute spellings of the night tariff times; "" for no unit.
_MINUTES: Final = frozenset({"", "m", "min", "mins", "minutes"})
MINUTES_PER_DAY: Final = 24 * 60
# The step of an annual goal without an advertised one.
GOAL_STEP: Final = 1.0
# The step of a night tariff time without an advertised one.
TIME_STEP: Final = 1.0


def is_unread_energy_entry(path: str) -> bool:
    """Whether the discovery leaves a path of the energy history or export
    unread (``/energy/history*``, ``/energy/export*``; not the two
    EcoDesign export values, R-13)."""
    return path not in EXPORT_VALUES and _UNREAD.fullmatch(path) is not None


# ---------------------------------------------------------------- currency
def decode_currency(value: object) -> str | None:
    """The currency text of a Base64 wire value; None unless it decodes to
    a short plain text (no control characters)."""
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        text = base64.b64decode(value.strip(), validate=True).decode("utf-8")
    except binascii.Error, UnicodeDecodeError, ValueError:
        return None
    return display_unit(text)


def encode_currency(text: str) -> str:
    """The Base64 wire value of a currency text."""
    return base64.b64encode(text.encode("utf-8")).decode("ascii")


def currency_options(values: Iterable[object]) -> dict[str, str]:
    """The listed currencies as shown text -> wire value, in list order.

    Only a value that decodes to a plain text and encodes back to exactly
    the same wire value counts, so writing an option sends what the
    controller listed; a second value with the same text is left out.
    """
    options: dict[str, str] = {}
    for value in values:
        text = decode_currency(value)
        if (
            text is None
            or not isinstance(value, str)
            or encode_currency(text) != value
            or text in options
        ):
            continue
        options[text] = value
    return options


# ------------------------------------------------------------ night tariff
def night_switch_values(values: Iterable[object]) -> tuple[str, str] | None:
    """The on and off wire values of the night tariff switch: exactly two
    listed values that read on/off or true/false in any case, else None."""
    texts = tuple(dict.fromkeys(value for value in values if isinstance(value, str)))
    if len(texts) != 2:
        return None
    by_case = {text.casefold(): text for text in texts}
    for on, off in NIGHT_SWITCH_PAIRS:
        if set(by_case) == {on, off}:
            return by_case[on], by_case[off]
    return None


def minute_of_day(value: object) -> int | None:
    """A whole minute after midnight (0 to 1439), else None."""
    if (
        isinstance(value, bool)
        or not isinstance(value, int | float)
        or not math.isfinite(value)
        or not float(value).is_integer()
        or not 0 <= value < MINUTES_PER_DAY
    ):
        return None
    return int(value)


def _time_of_day(
    _resource: Resource, value: JsonScalar, _related: Mapping[str, Resource]
) -> str | None:
    """A start or end is a minute of the day, even if the limits allow more."""
    return TIME_OF_DAY_INVALID if minute_of_day(value) is None else None


# ---------------------------------------------------------------- policies
GAS_UNIT_POLICY: Final = EnumWritePolicy(
    GAS_UNIT_PATTERN,
    frozenset({"stringValue"}),
    frozenset(GAS_UNITS),
    known_only=True,
    enabled_by_default=False,
    options_rule="subset",
    min_options=2,
)
GAS_TYPE_POLICY: Final = EnumWritePolicy(
    GAS_TYPE_PATTERN,
    frozenset({"stringValue"}),
    frozenset(GAS_TYPES),
    known_only=True,
    enabled_by_default=False,
    options_rule="subset",
    min_options=2,
)
# Written by the selection of ``rrc_energy_entities`` only, which shows the
# listed values decoded (``currency_options``).
CURRENCY_POLICY: Final = EnumWritePolicy(
    CURRENCY_PATTERN,
    frozenset({"stringValue"}),
    frozenset(),
    enabled_by_default=False,
    min_options=2,
    create_entity=False,
)
# Written by the switch of ``rrc_energy_entities`` only, with the two values
# the controller lists (``night_switch_values``).
NIGHT_ENABLE_POLICY: Final = EnumWritePolicy(
    NIGHT_ENABLE_PATTERN,
    frozenset({"stringValue"}),
    frozenset(),
    enabled_by_default=False,
    min_options=2,
    create_entity=False,
)
# The prices like the prices of a hybrid plant (``hybrid_controls``): the
# unit as reported, both limits within 0 to 1000.
PRICE_POLICY: Final = NumberWritePolicy(
    PRICE_PATTERN,
    "",
    PRICE_STEP,
    enabled_by_default=False,
    strict_grid=True,
    free_unit=True,
    plausible_range=PRICE_RANGE,
)
NIGHT_PRICE_POLICY: Final = NumberWritePolicy(
    NIGHT_PRICE_PATTERN,
    "",
    PRICE_STEP,
    enabled_by_default=False,
    strict_grid=True,
    free_unit=True,
    plausible_range=PRICE_RANGE,
)
ANNUAL_GOAL_POLICY: Final = NumberWritePolicy(
    ANNUAL_GOAL_PATTERN,
    "",
    GOAL_STEP,
    enabled_by_default=False,
    strict_grid=True,
    free_unit=True,
)
# L-02: the correction factor of the boiler values as a number within the
# reported limits and on the reported step (else whole percent), only where
# the controller reports it writable; a configuration entity, disabled. A
# changed factor rebuilds the imported statistics (``rebuild_reason``
# "offset"). A reading of 0 is never written back as 100.
OFFSET_POLICY: Final = NumberWritePolicy(
    OFFSET_PATTERN,
    "%",
    1.0,
    enabled_by_default=False,
    strict_grid=True,
    accepted_units=frozenset({"%", ""}),
    plausible_range=(0.0, 1000.0),
)
# Written by the time entities of ``rrc_energy_entities``, not as numbers.
NIGHT_TIME_POLICY: Final = NumberWritePolicy(
    NIGHT_TIME_PATTERN,
    "mins",
    TIME_STEP,
    enabled_by_default=False,
    wire_integer=True,
    strict_grid=True,
    accepted_units=_MINUTES,
    create_entity=False,
    plausible_range=(0.0, float(MINUTES_PER_DAY)),
    resource_types=frozenset({"floatValue", "integerValue"}),
    value_check=_time_of_day,
)

NAMES: Final = MappingProxyType(
    {
        OFFSET_PATTERN: (
            "Korrekturfaktor Kesselwerte",
            "Boiler values correction factor",
        ),
        DAY_AVERAGE_PATTERN: ("Strom letzte 24 h", "Electricity last 24 h"),
        MONTH_AVERAGE_PATTERN: (
            "Strom Tagesmittel 30 Tage",
            "Electricity daily average 30 days",
        ),
        CURRENCY_PATTERN: ("Währung", "Currency"),
        GAS_UNIT_PATTERN: ("Anzeigeeinheit Gas", "Gas display unit"),
        GAS_TYPE_PATTERN: ("Gasart", "Gas type"),
        ELECTRICITY_PRICE_PATTERN: ("Strompreis", "Electricity price"),
        GAS_PRICE_PATTERN: ("Brennstoffpreis", "Fuel price"),
        r"^/energy/electricity/annualGoal$": (
            "Jahresziel Strom",
            "Annual goal electricity",
        ),
        r"^/energy/gas/annualGoal$": ("Jahresziel Gas", "Annual goal gas"),
        r"^/energy/oil/annualGoal$": ("Jahresziel Öl", "Annual goal oil"),
        NIGHT_ENABLE_PATTERN: ("Nachttarif", "Night tariff"),
        NIGHT_PRICE_PATTERN: ("Preis Nachttarif", "Night tariff price"),
        NIGHT_START_PATTERN: ("Beginn Nachttarif", "Night tariff start"),
        NIGHT_END_PATTERN: ("Ende Nachttarif", "Night tariff end"),
        rf"^{EXPORT_STATUS}$": ("EcoDesign-Exportstatus", "EcoDesign export status"),
        rf"^{EXPORT_COEFFICIENT}$": (
            "EcoDesign-Exportkoeffizient",
            "EcoDesign export coefficient",
        ),
    }
)
ENTITY_KEYS: Final = MappingProxyType(
    {
        CURRENCY_PATTERN: MappingProxyType({"select": "rrc_energy_currency"}),
        GAS_UNIT_PATTERN: MappingProxyType({"select": "rrc_energy_gas_unit"}),
        GAS_TYPE_PATTERN: MappingProxyType({"select": "rrc_energy_gas_type"}),
        ELECTRICITY_PRICE_PATTERN: MappingProxyType(
            {"number": "rrc_energy_price_electricity"}
        ),
        GAS_PRICE_PATTERN: MappingProxyType({"number": "rrc_energy_price_gas"}),
        **{
            rf"^/energy/{kind}/annualGoal$": MappingProxyType(
                {"number": f"rrc_energy_annual_goal_{kind}"}
            )
            for kind in ("electricity", "gas", "oil")
        },
        NIGHT_ENABLE_PATTERN: MappingProxyType({"switch": "rrc_energy_night_tariff"}),
        NIGHT_PRICE_PATTERN: MappingProxyType(
            {"number": "rrc_energy_night_tariff_price"}
        ),
        NIGHT_START_PATTERN: MappingProxyType(
            {"time": "rrc_energy_night_tariff_start"}
        ),
        NIGHT_END_PATTERN: MappingProxyType({"time": "rrc_energy_night_tariff_end"}),
        OFFSET_PATTERN: MappingProxyType({"number": "rrc_energy_correction_factor"}),
    }
)
# Option keys of the selections (lower case for the translation files).
OPTION_KEYS: Final = MappingProxyType(
    {
        GAS_UNIT_PATTERN: MappingProxyType(
            {"m3": "m3", "MBtu": "mbtu", "kWh": "kwh", "L": "l"}
        ),
        GAS_TYPE_PATTERN: MappingProxyType({"natural": "natural", "lpg": "lpg"}),
    }
)
_CONTROL_PATTERNS: Final = (
    CURRENCY_PATTERN,
    GAS_UNIT_PATTERN,
    GAS_TYPE_PATTERN,
    PRICE_PATTERN,
    ANNUAL_GOAL_PATTERN,
    NIGHT_ENABLE_PATTERN,
    NIGHT_PRICE_PATTERN,
    NIGHT_TIME_PATTERN,
)
EXPORT_STATUS_PATTERN: Final = rf"^{EXPORT_STATUS}$"
EXPORT_COEFFICIENT_PATTERN: Final = rf"^{EXPORT_COEFFICIENT}$"
_SENSOR_PATTERNS: Final = (
    OFFSET_PATTERN,
    DAY_AVERAGE_PATTERN,
    MONTH_AVERAGE_PATTERN,
    EXPORT_STATUS_PATTERN,
    EXPORT_COEFFICIENT_PATTERN,
)
_CATEGORIES: Final[Mapping[str, Category]] = MappingProxyType(
    dict.fromkeys((*_CONTROL_PATTERNS, OFFSET_PATTERN), "config")
)
ICONS: Final = MappingProxyType(
    {
        OFFSET_PATTERN: "mdi:percent-outline",
        DAY_AVERAGE_PATTERN: "mdi:lightning-bolt-outline",
        MONTH_AVERAGE_PATTERN: "mdi:lightning-bolt-outline",
        CURRENCY_PATTERN: "mdi:cash",
        GAS_UNIT_PATTERN: "mdi:ruler",
        GAS_TYPE_PATTERN: "mdi:fire",
        PRICE_PATTERN: "mdi:cash",
        ANNUAL_GOAL_PATTERN: "mdi:flag-checkered",
        NIGHT_ENABLE_PATTERN: "mdi:weather-night",
        NIGHT_PRICE_PATTERN: "mdi:cash",
        NIGHT_TIME_PATTERN: "mdi:clock-outline",
        EXPORT_STATUS_PATTERN: "mdi:file-export-outline",
        EXPORT_COEFFICIENT_PATTERN: "mdi:file-export-outline",
    }
)

# The leaves probed below their containers, also when these do not name them.
ENERGY_CHILDREN: Final = (
    "offset",
    "electricity/dayAverage",
    "electricity/monthAverage",
    "electricity/price",
    "gas/price",
    "gas/unit",
    "gas/type",
    "currency",
    "electricity/annualGoal",
    "gas/annualGoal",
    "oil/annualGoal",
    # R-13: the EcoDesign export values, two more probes at the end.
    "exportStatus",
    "exportCoefficient",
)
NIGHT_CHILDREN: Final = (
    "night/electricity/enable",
    "night/electricity/price",
    "night/electricity/startTime",
    "night/electricity/endTime",
)
# Leaf token (diagnostics) -> path.
_TOKENS: Final = MappingProxyType(
    {
        **{child.replace("/", "_"): f"{ENERGY}/{child}" for child in ENERGY_CHILDREN},
        **{
            f"night_{child.rsplit('/', 1)[-1]}": f"{TARIFF}/{child}"
            for child in NIGHT_CHILDREN
        },
    }
)


def _diagnostics(resources: Mapping[str, Resource]) -> Mapping[str, object]:
    """S12: which settings were read and reported writable, by fixed token;
    the number of usable listed currencies. No value, unit or currency."""
    read = sorted(token for token, path in _TOKENS.items() if path in resources)
    writable = sorted(
        token
        for token, path in _TOKENS.items()
        if (resource := resources.get(path)) is not None and resource.metadata.writable
    )
    currency = resources.get(CURRENCY)
    return {
        "energy_settings": {
            "read": read,
            "writable": writable,
            "currency_option_count": (
                len(currency_options(currency.metadata.allowed_values))
                if currency is not None
                else 0
            ),
        }
    }


CONTRACT = RrcContract(
    name="energy",
    enum_policies=(
        GAS_UNIT_POLICY,
        GAS_TYPE_POLICY,
        CURRENCY_POLICY,
        NIGHT_ENABLE_POLICY,
    ),
    number_policies=(
        PRICE_POLICY,
        NIGHT_PRICE_POLICY,
        ANNUAL_GOAL_POLICY,
        NIGHT_TIME_POLICY,
        OFFSET_POLICY,
    ),
    poll_groups=MappingProxyType(
        {ENERGY_LEAVES: PollGroup.SLOW, NIGHT_LEAVES: PollGroup.SLOW}
    ),
    names=NAMES,
    entity_keys=ENTITY_KEYS,
    option_keys=OPTION_KEYS,
    # The generic reading of every path stays a disabled diagnostic sensor:
    # the controls and the sensors of ``rrc_energy_entities`` show them.
    read_only_mirrors=(*_SENSOR_PATTERNS, *_CONTROL_PATTERNS),
    extra_roots=(ENERGY,),
    read_last=True,
    optional_children=MappingProxyType(
        {rf"^{ENERGY}$": ENERGY_CHILDREN, rf"^{TARIFF}$": NIGHT_CHILDREN}
    ),
    diagnostics=_diagnostics,
    default_enabled=MappingProxyType({ENERGY_LEAVES: False, NIGHT_LEAVES: False}),
    categories=_CATEGORIES,
    icons=ICONS,
)
