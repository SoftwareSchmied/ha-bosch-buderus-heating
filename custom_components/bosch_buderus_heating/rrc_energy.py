"""CT-G05: the daily energy history of an RRC 2.0 room controller.

Pure, without Home Assistant imports: the wire records, the stored state and
one bounded read cycle. ``rrc_energy_statistics`` runs the cycle and imports
the result as external statistics. Everything here is expected, untested on
real hardware (W5-E1): every energy value is taken as kWh, gas included,
whatever gas unit the controller shows (P14.1). The history carries no unit
of its own; the gas unit only converts the fuel for the costs.

The history is never a discovered resource and never the state of an entity
(P39). A cycle sends at most ``MAX_REQUESTS`` requests. A first filling
reads every day the controller keeps, over as many cycles as it takes
(P14.2); only the digests of older days are kept for ``DIGEST_DAYS``.

Once per plant, and again whenever the correction factor of the boiler
values changes, the whole history is read a second time next to the running
import and every sum is written anew in one go (P14.1, P14.2, P14.7): see
``run_cycle``. Hourly values (P14.6), the costs (P14.8) and the
environmental energy (P14.3) are built on the same days.

Every cycle reads again from the last day the controller is known to have:
that day may have been the running one when it was read, and a full history
drops its oldest days, so neither the day after it nor a stored entry index
alone is a safe start.
"""

from __future__ import annotations

import json
import math
import re
import zlib
from collections.abc import Awaitable, Callable, Iterable, Mapping
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from typing import Final, Literal, Protocol

from .numbers import finite_number
from .pointt import (
    PointTError,
    RateLimited,
    ResourceError,
    ServiceUnavailable,
    UnexpectedHttpStatus,
)
from .pointt.bulk import MAX_QUERY_POSITION
from .pointt.exceptions import SignInRateLimited
from .pointt.models import JsonValue
from .stored_dates import iso_day as _iso
from .stored_dates import stored_day as _day
from .stored_dates import stored_time as _when

HISTORY_PATH: Final = "/energy/history"
ENTRIES_PATH: Final = "/energy/historyEntries"
GAS_UNIT_PATH: Final = "/energy/gas/unit"
HOURLY_PATH: Final = "/energy/historyHourly"
FIRMWARE_PATH: Final = "/gateway/versionFirmware"
HEAT_SOURCE_TYPE_PATH: Final = "/heatSources/type"
# Firmware from which the history is read by date instead of by entry.
DATE_QUERY_FIRMWARE: Final = (5, 3, 0)
# Firmware from which the controller keeps hourly values (P14.6).
HOURLY_FIRMWARE: Final = (5, 3, 0)
MAX_REQUESTS: Final = 8
# P14.2: the digest of an older day is kept this long; it only bounds the
# private store, never the import.
DIGEST_DAYS: Final = 400
# P14.6: the hours of a day are taken when they add up to its daily value
# within this much.
HOURLY_TOLERANCE: Final = 0.05
# A past day that changes is recalculated if it is this recent at most.
RECOMPUTE_DAYS: Final = 31
# The gas unit is read again after this long.
GAS_UNIT_MAX_AGE: Final = timedelta(hours=24)
# A gas unit never read that answers with 5xx holds the import for this
# long; only then are the days taken without a gas price.
GAS_UNIT_WAIT: Final = timedelta(hours=24)
STATE_VERSION: Final = 1
# P31/CT-B06: a controller answers HTTP 500 for a path it does not have.
# After this many cycles in a row ending in 5xx the query form counts as
# refused, so a plant without a history is not asked every cycle.
MAX_SERVER_ERROR_CYCLES: Final = 3
# A heat source type answered with 5xx holds the days with older keys for
# this long; only then are they taken without those keys.
HEAT_SOURCE_WAIT: Final = timedelta(hours=24)
# A form refused in both shapes is tried again after this wait, like the
# pause of the running import.
UNSUPPORTED_WAIT: Final = timedelta(days=7)

type Mode = Literal["date", "entry"]
# "derived": calculated from other values of the same day and allowed to be
# negative (the environmental energy, P14.3).
type Kind = Literal["energy", "gas", "temperature", "derived"]
# What the older keys ``eCH``/``eHW`` measure: the heat pump's electricity on
# a heat pump or hybrid plant, gas on any other (boiler, no appliance,
# unknown type).
type Legacy = Literal["electricity", "gas"]
_DATE = re.compile(r"(\d{2})-(\d{2})-(\d{4})")
_NUMBER = re.compile(r"-?(?:\d+(?:\.\d*)?|\.\d+)")
_FIRMWARE = re.compile(r"(\d{1,3})\.(\d{1,3})(?:\.(\d{1,3}))?")
_MAX_VALUE = 1_000_000.0


@dataclass(frozen=True, slots=True)
class EnergyKey:
    """One value of a daily record and the statistic it becomes."""

    wire: str
    slug: str
    kind: Kind

    @property
    def name_key(self) -> str:
        """The translation key of the statistic's name (``name_translations``)."""
        return f"name_part_energy_history_{self.slug}"


KEYS: Final[tuple[EnergyKey, ...]] = (
    EnergyKey("eCh", "heat_pump_electricity_heating", "energy"),
    EnergyKey("eHw", "heat_pump_electricity_hot_water", "energy"),
    EnergyKey("eCo", "heat_pump_electricity_cooling", "energy"),
    EnergyKey("eChB", "boiler_electricity_heating", "energy"),
    EnergyKey("eHwB", "boiler_electricity_hot_water", "energy"),
    EnergyKey("aCh", "electric_heater_heating", "energy"),
    EnergyKey("aHw", "electric_heater_hot_water", "energy"),
    EnergyKey("pS", "solar_electricity_produced", "energy"),
    EnergyKey("pChH", "heat_pump_heat_heating", "energy"),
    EnergyKey("pHwH", "heat_pump_heat_hot_water", "energy"),
    EnergyKey("pCo", "heat_pump_cooling_produced", "energy"),
    EnergyKey("pChB", "boiler_heat_heating", "energy"),
    EnergyKey("pHwB", "boiler_heat_hot_water", "energy"),
    EnergyKey("gCh", "gas_heating", "gas"),
    EnergyKey("gHw", "gas_hot_water", "gas"),
    EnergyKey("T", "outdoor_temperature", "temperature"),
    # P14.3: the heat pump's heat less its electricity, per category and in
    # total, cooling included. A day below zero stays below zero.
    EnergyKey("", "environmental_energy_heating", "derived"),
    EnergyKey("", "environmental_energy_hot_water", "derived"),
    EnergyKey("", "environmental_energy_cooling", "derived"),
    EnergyKey("", "environmental_energy_total", "derived"),
)
KEY_BY_SLUG: Final = {key.slug: key for key in KEYS}
# P14.3: each derived value, the heat it starts from and the electricity
# taken off; a day gets it once it has a heat and an electricity value.
DERIVED: Final[tuple[tuple[str, tuple[str, ...], tuple[str, ...]], ...]] = (
    (
        "environmental_energy_heating",
        ("heat_pump_heat_heating",),
        ("heat_pump_electricity_heating",),
    ),
    (
        "environmental_energy_hot_water",
        ("heat_pump_heat_hot_water",),
        ("heat_pump_electricity_hot_water",),
    ),
    (
        "environmental_energy_cooling",
        ("heat_pump_cooling_produced",),
        ("heat_pump_electricity_cooling",),
    ),
    (
        "environmental_energy_total",
        (
            "heat_pump_heat_heating",
            "heat_pump_heat_hot_water",
            "heat_pump_cooling_produced",
        ),
        (
            "heat_pump_electricity_heating",
            "heat_pump_electricity_hot_water",
            "heat_pump_electricity_cooling",
        ),
    ),
)
# P14.7: the boiler values the correction factor applies to.
CORRECTED: Final = frozenset(
    {"boiler_heat_heating", "boiler_heat_hot_water", "gas_heating", "gas_hot_water"}
)
# P14.8: the price each value costs with; heat, solar, the temperature and
# the environmental energy cost nothing.
COST_GROUPS: Final[Mapping[str, str]] = {
    "heat_pump_electricity_heating": "electricity",
    "heat_pump_electricity_hot_water": "electricity",
    "heat_pump_electricity_cooling": "electricity",
    "boiler_electricity_heating": "electricity",
    "boiler_electricity_hot_water": "electricity",
    "electric_heater_heating": "electricity",
    "electric_heater_hot_water": "electricity",
    "gas_heating": "fuel",
    "gas_hot_water": "fuel",
}
COST_SUFFIX: Final = "_cost"
# An older key -> the key it stands for on an electric plant and on any
# other plant. It is read only when that key itself is missing.
LEGACY_KEYS: Final[Mapping[str, tuple[str, str]]] = {
    "eCH": ("eCh", "gCh"),
    "eHW": ("eHw", "gHw"),
}
_ELECTRIC_SOURCES: Final = frozenset({"heatpump", "hybrid", "hybridgas", "hybridoil"})


def legacy_meaning(heat_source_type: object) -> Legacy:
    """What ``eCH``/``eHW`` measure on a plant with this heat source type.

    A heat pump or a hybrid plant: the heat pump's electricity. A boiler, no
    appliance, an unknown or a missing type: gas, so gas never becomes heat
    pump electricity.
    """
    if isinstance(heat_source_type, str):
        text = re.sub(r"[^a-z]", "", heat_source_type.casefold())
        if text in _ELECTRIC_SOURCES:
            return "electricity"
    return "gas"


def is_heat_pump_only(heat_source_type: object) -> bool:
    """Whether a room controller's heat source type is a heat pump alone.

    Normalised like ``legacy_meaning`` (letters only, any case); true only
    for ``heatpump``. A hybrid plant, a boiler, no appliance, an unknown
    or a missing type is not.
    """
    return (
        isinstance(heat_source_type, str)
        and re.sub(r"[^a-z]", "", heat_source_type.casefold()) == "heatpump"
    )


def uses_legacy_keys(items: Iterable[object]) -> bool:
    """Whether an answer carries a value under an older key."""
    return any(
        isinstance(item, dict)
        and any(item.get(name) is not None for name in LEGACY_KEYS)
        for item in items
    )


class HistoryRefused(PointTError):
    """The controller refused the chosen form of the history query (400/404)."""


@dataclass(frozen=True, slots=True)
class DayRecord:
    """The values of one completed day, by statistic slug."""

    day: date
    values: Mapping[str, float]


def parse_day(text: object) -> date | None:
    """A record date ``dd-MM-yyyy``; placeholders and impossible dates fail."""
    if not isinstance(text, str) or (match := _DATE.fullmatch(text.strip())) is None:
        return None
    day, month, year = (int(part) for part in match.groups())
    try:
        return date(year, month, day)
    except ValueError:
        return None


def _number(value: object) -> float | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, str) and _NUMBER.fullmatch(value.strip()):
        value = float(value)
    return finite_number(value)


def _wire_names(wire: str, legacy: Legacy | None) -> tuple[str, ...]:
    """The key itself, then the older key that stands for it on this plant."""
    if legacy is None:
        return (wire,)
    index = 0 if legacy == "electricity" else 1
    return (wire, *(old for old, meant in LEGACY_KEYS.items() if meant[index] == wire))


def _record(item: object, legacy: Legacy | None) -> DayRecord | None:
    if not isinstance(item, dict):
        return None
    day = parse_day(item.get("d"))
    if day is None:
        return None
    values: dict[str, float] = {}
    for key in KEYS:
        if key.kind == "derived":
            continue
        raw = next(
            (
                item[name]
                for name in _wire_names(key.wire, legacy)
                if name in item and item[name] is not None
            ),
            None,
        )
        number = _number(raw)
        if number is None:
            continue
        if key.kind == "temperature":
            if -60.0 <= number <= 70.0:
                values[key.slug] = number
        elif 0.0 <= number <= _MAX_VALUE:
            # Never a negative amount: a sum must not run backwards.
            values[key.slug] = number
    return DayRecord(day, values)


def day_values(values: Mapping[str, float], offset_percent: float) -> dict[str, float]:
    """The values of a day as imported: the boiler values corrected by the
    factor (P14.7), and the environmental energy added (P14.3)."""
    result = {
        slug: (
            round(value * offset_percent / 100.0, 6)
            if slug in CORRECTED and offset_percent != 100.0
            else value
        )
        for slug, value in values.items()
    }
    for slug, heat, electricity in DERIVED:
        produced = [result[name] for name in heat if name in result]
        used = [result[name] for name in electricity if name in result]
        if produced and used:
            result[slug] = round(sum(produced) - sum(used), 6)
    return result


_GAS_UNITS: Final = frozenset({"kwh", "m3", "l", "mbtu"})


def gas_unit_token(unit: object) -> str | None:
    """The gas unit the controller shows as a plain token: ``kwh``, ``m3``,
    ``l``, ``mbtu`` or ``other`` (never its text); None without an answer."""
    if not isinstance(unit, str):
        return None
    text = unit.strip().casefold().replace("³", "3")
    return text if text in _GAS_UNITS else "other"


def applied_offset(
    value: object, minimum: float | None = None, maximum: float | None = None
) -> tuple[float | None, bool]:
    """P14.7: the correction factor in percent to apply, and whether the
    reported value is invalid.

    No value or 0 is 100, as on the controller's own energy view (the
    integration never writes 100 back). A negative or non-finite value, or
    one outside the reported limits, is invalid and applies nothing new.
    """
    if value is None:
        return 100.0, False
    number = _number(value)
    if number is None or number < 0:
        return None, True
    if number == 0:
        return 100.0, False
    if (minimum is not None and number < minimum) or (
        maximum is not None and number > maximum
    ):
        return None, True
    return number, False


# P14.8: the amount of fuel in one kWh, by the gas unit (and gas type).
NATURAL_GAS_M3_PER_KWH: Final = 0.12307692
LPG_M3_PER_KWH: Final = 0.040742416
MBTU_PER_KWH: Final = 3.4121463
LITRES_PER_KWH: Final = 0.094339624
_MAX_PRICE: Final = 1000.0


def valid_price(value: object) -> float | None:
    """A price above zero and at most 1000 per unit; anything else None."""
    number = _number(value)
    if number is None or not 0.0 < number <= _MAX_PRICE:
        return None
    return number


def fuel_per_kwh(unit: str | None, gas_type: str | None, fuel: str) -> float | None:
    """How much of its unit one kWh of fuel is, for the fuel price.

    ``fuel`` "oil" (an oil hybrid, priced per litre) always converts to
    litres. Gas follows the unit the controller shows: kWh (also without an
    answer) as is, m³ by the gas type (natural gas or LPG), MBtu, litres.
    An unknown unit or an m³ without a known gas type costs nothing rather
    than a wrong amount.
    """
    if fuel == "oil":
        return LITRES_PER_KWH
    if unit in (None, "kwh"):
        return 1.0
    if unit == "m3":
        kind = re.sub(r"[^a-z]", "", gas_type.casefold()) if gas_type else ""
        return {"natural": NATURAL_GAS_M3_PER_KWH, "lpg": LPG_M3_PER_KWH}.get(kind)
    if unit == "mbtu":
        return MBTU_PER_KWH
    if unit == "l":
        return LITRES_PER_KWH
    return None


def hourly_page(payload: JsonValue) -> tuple[list[object], int | None]:
    """P14.6: the records of one page of hourly values and its ``next``.

    The records come like the daily ones (``value`` or ``values``), each
    with its hour in ``h``; ``next`` names the following page (a number,
    also sent as text) and is missing (or 0) on the last one. A ``next``
    no query could name ends the pages.
    """
    if not isinstance(payload, dict):
        return [], None
    raw_values = payload.get("values")
    values = raw_values if isinstance(raw_values, list) else []
    following = payload.get("next")
    if isinstance(following, str) and following.strip().isdigit():
        try:
            following = int(following.strip())
        except ValueError:  # P84: a superscript digit, more digits than int() reads
            following = None
    if (
        isinstance(following, bool)
        or not isinstance(following, int)
        or not 0 < following <= MAX_QUERY_POSITION
    ):
        following = None
    return history_items(payload.get("value"), values), following


def history_items(value: JsonValue, values: Iterable[JsonValue] = ()) -> list[object]:
    """The record list of a history answer (``value`` or ``values``)."""
    if isinstance(value, list):
        return list[object](value)
    listed = list[object](values)
    if listed:
        return listed
    if isinstance(value, dict) and isinstance(inner := value.get("value"), list):
        return list[object](inner)
    return []


def parse_records(
    items: Iterable[object], legacy: Legacy | None = None
) -> tuple[list[DayRecord], int]:
    """Valid daily records in their order, and the number of invalid ones.

    The older keys ``eCH``/``eHW`` are read only with their ``legacy``
    meaning; without it they are left out, never guessed.
    """
    records: list[DayRecord] = []
    invalid = 0
    for item in items:
        record = _record(item, legacy)
        if record is None:
            invalid += 1
        else:
            records.append(record)
    return records, invalid


def firmware_version(value: object) -> tuple[int, int, int] | None:
    """``05.03.00`` as (5, 3, 0); anything else None."""
    if not isinstance(value, str):
        return None
    match = _FIRMWARE.match(value.strip().lstrip("vV"))
    if match is None:
        return None
    major, minor, patch = match.groups()
    return int(major), int(minor), int(patch or 0)


def preferred_mode(firmware: object) -> Mode:
    """S10: by date from 5.3.0 on, else by entry (also without a version)."""
    version = firmware_version(firmware)
    return "date" if version is not None and version >= DATE_QUERY_FIRMWARE else "entry"


def _other(mode: Mode) -> Mode:
    return "entry" if mode == "date" else "date"


def _float_map(value: object, slugs: Iterable[str] = KEY_BY_SLUG) -> dict[str, float]:
    result: dict[str, float] = {}
    if not isinstance(value, dict):
        return result
    known = set(slugs)
    for slug, raw in value.items():
        number = _number(raw)
        if slug not in known or number is None:
            continue
        kind = KEY_BY_SLUG[slug].kind if slug in KEY_BY_SLUG else "energy"
        if kind in ("temperature", "derived") or number >= 0:
            result[slug] = number
    return result


def _day_map[T](value: object, read: Callable[[object], T | None]) -> dict[date, T]:
    result: dict[date, T] = {}
    if isinstance(value, dict):
        for text, item in value.items():
            if (day := _day(text)) is not None and (parsed := read(item)) is not None:
                result[day] = parsed
    return result


def _hours(value: object) -> dict[str, dict[int, float]] | None:
    """The stored hours of one day: slug -> hour -> value."""
    if not isinstance(value, dict):
        return None
    result: dict[str, dict[int, float]] = {}
    for slug, hours in value.items():
        if slug not in KEY_BY_SLUG or not isinstance(hours, dict):
            continue
        read: dict[int, float] = {}
        for text, raw in hours.items():
            number = _number(raw)
            if (
                isinstance(text, str)
                and text.isdigit()
                and number is not None
                and 0 <= (hour := int(text)) <= 23
            ):
                read[hour] = number
        if read:
            result[slug] = read
    return result


_PRICE_GROUPS: Final = ("electricity", "fuel")


@dataclass(slots=True)
class HistoryState:
    """What one gateway's history import has reached; stored privately.

    The sum of a statistic at a day is ``base`` plus every value of
    ``recent`` up to that day, less its ``offsets`` (the sum before its first
    imported day). ``recent`` holds the last ``RECOMPUTE_DAYS`` days, so a
    changed day among them can be recalculated. The costs (P14.8) work the
    same way with ``cost_base``, ``cost_active`` and the prices of each day.
    """

    mode: Mode | None = None
    # The other form after the chosen one was refused; not switched back
    # until a week after both forms were refused.
    switched: bool = False
    unsupported: bool = False
    # When neither form answered (the import or the second reading); a week
    # later it begins again in its first form.
    unsupported_since: datetime | None = None
    firmware: str | None = None
    # By entry: the index of the first entry not known as a completed day.
    position: int | None = None
    entries: int | None = None
    last_day: date | None = None
    # By date: the newest completed day the controller answered; the next
    # cycle asks from this day on, which it has for sure.
    cursor: date | None = None
    # Days up to this one are in statistics recorded before this state
    # began: they are never written again, the sums go on from those rows.
    floor: date | None = None
    statistics_checked: bool = False
    # What the older keys eCH/eHW measure on this plant, once known.
    heat_source: Legacy | None = None
    # Cycles in a row whose type read ended in 5xx, and when the first did.
    heat_source_errors: int = 0
    heat_source_unreadable_since: datetime | None = None
    base: dict[str, float] = field(default_factory=dict)
    recent: dict[date, dict[str, float]] = field(default_factory=dict)
    # Statistics with at least one value other than zero, and their offsets.
    active: dict[str, float] = field(default_factory=dict)
    # A short digest of every older day, to notice a change outside the
    # recalculation window (counted, never recalculated).
    digests: dict[date, str] = field(default_factory=dict)
    # The gas unit reads "kWh" (P14.1: gas is imported in any unit).
    gas_unit_confirmed: bool | None = None
    # The gas unit as a token (``gas_unit_token``), None without an answer.
    gas_unit: str | None = None
    gas_checked_at: datetime | None = None
    # Since when a gas unit never read answers with 5xx.
    gas_unit_open_since: datetime | None = None
    # A gas value above zero was read.
    gas_seen: bool = False
    server_errors: int = 0
    next_due: datetime | None = None
    reason: str | None = None
    cycles: int = 0
    last_requests: int = 0
    imported_days: int = 0
    invalid_records: int = 0
    # Valid daily records in the answers, taken or not; a record read again
    # counts again (a count, never a value).
    records_seen: int = 0
    old_changes: int = 0
    # P14.2: the oldest imported day, and whether the import has reached
    # the running day once.
    first_day: date | None = None
    caught_up: bool = False
    # P14.1/P14.2 (U-32): the whole history was read once again after the
    # update, or did not need to be (a first filling reads all of it).
    reloaded: bool = False
    # The second reading of the whole history while it runs: its own state,
    # the rows it has built so far and why it runs ("history", "offset").
    rebuild: HistoryState | None = None
    rebuild_rows: dict[str, dict[date, float]] = field(default_factory=dict)
    rebuild_reason: str | None = None
    rebuilds: int = 0
    # P14.7: the correction factor applied to the boiler values (percent),
    # and whether the controller reports one that cannot be applied.
    offset_percent: float = 100.0
    offset_invalid: bool = False
    # P14.8: the price per kWh of each day of ``recent`` when it was imported.
    prices: dict[date, dict[str, float]] = field(default_factory=dict)
    cost_base: dict[str, float] = field(default_factory=dict)
    cost_active: dict[str, float] = field(default_factory=dict)
    # P14.6: the hours of recent days that add up to their daily value, the
    # days of the recalculation window written hour by hour, the firmware
    # that refused the hourly values, and counts of the last hourly read.
    hourly: dict[date, dict[str, dict[int, float]]] = field(default_factory=dict)
    hourly_days: set[date] = field(default_factory=set)
    hourly_refused: str | None = None
    hourly_pages: int = 0
    hourly_mismatches: int = 0
    # X96: where the hourly pages go on when the budget ended between two
    # pages: the page the unfinished day began on, and that day.
    hourly_resume: tuple[int, date] | None = None

    def to_dict(self) -> dict[str, object]:
        return {
            "version": STATE_VERSION,
            "mode": self.mode,
            "switched": self.switched,
            "unsupported": self.unsupported,
            "firmware": self.firmware,
            "position": self.position,
            "entries": self.entries,
            "last_day": _iso(self.last_day),
            "cursor": _iso(self.cursor),
            "floor": _iso(self.floor),
            "statistics_checked": self.statistics_checked,
            "heat_source": self.heat_source,
            "heat_source_errors": self.heat_source_errors,
            "heat_source_unreadable_since": (
                self.heat_source_unreadable_since.isoformat()
                if self.heat_source_unreadable_since
                else None
            ),
            "base": dict(self.base),
            "recent": {
                day.isoformat(): dict(values)
                for day, values in sorted(self.recent.items())
            },
            "active": dict(self.active),
            "digests": {
                day.isoformat(): digest for day, digest in sorted(self.digests.items())
            },
            "gas_unit_confirmed": self.gas_unit_confirmed,
            "gas_unit": self.gas_unit,
            "gas_seen": self.gas_seen,
            "server_errors": self.server_errors,
            "gas_checked_at": (
                self.gas_checked_at.isoformat() if self.gas_checked_at else None
            ),
            "gas_unit_open_since": (
                self.gas_unit_open_since.isoformat()
                if self.gas_unit_open_since
                else None
            ),
            "unsupported_since": (
                self.unsupported_since.isoformat() if self.unsupported_since else None
            ),
            "next_due": self.next_due.isoformat() if self.next_due else None,
            "reason": self.reason,
            "cycles": self.cycles,
            "last_requests": self.last_requests,
            "imported_days": self.imported_days,
            "invalid_records": self.invalid_records,
            "records_seen": self.records_seen,
            "old_changes": self.old_changes,
            "first_day": _iso(self.first_day),
            "caught_up": self.caught_up,
            "reloaded": self.reloaded,
            "rebuild": self.rebuild.to_dict() if self.rebuild is not None else None,
            "rebuild_rows": {
                slug: {day.isoformat(): value for day, value in sorted(rows.items())}
                for slug, rows in self.rebuild_rows.items()
            },
            "rebuild_reason": self.rebuild_reason,
            "rebuilds": self.rebuilds,
            "offset_percent": self.offset_percent,
            "offset_invalid": self.offset_invalid,
            "prices": {
                day.isoformat(): dict(prices)
                for day, prices in sorted(self.prices.items())
            },
            "cost_base": dict(self.cost_base),
            "cost_active": dict(self.cost_active),
            "hourly": {
                day.isoformat(): {
                    slug: {str(hour): value for hour, value in sorted(hours.items())}
                    for slug, hours in slugs.items()
                }
                for day, slugs in sorted(self.hourly.items())
            },
            "hourly_days": sorted(day.isoformat() for day in self.hourly_days),
            "hourly_refused": self.hourly_refused,
            "hourly_pages": self.hourly_pages,
            "hourly_mismatches": self.hourly_mismatches,
            "hourly_resume": (
                {
                    "page": self.hourly_resume[0],
                    "day": self.hourly_resume[1].isoformat(),
                }
                if self.hourly_resume is not None
                else None
            ),
        }

    @classmethod
    def from_dict(cls, data: object, *, nested: bool = False) -> HistoryState:
        """A stored state; anything unreadable starts over (never a guess)."""
        if not isinstance(data, dict) or data.get("version") != STATE_VERSION:
            return cls()

        def integer(name: str) -> int | None:
            value = data.get(name)
            if isinstance(value, bool) or not isinstance(value, int) or value < 0:
                return None
            return value

        mode = data.get("mode")
        recent = _day_map(data.get("recent"), _float_map)
        digests = _day_map(
            data.get("digests"), lambda item: item if isinstance(item, str) else None
        )
        last_day = _day(data.get("last_day"))
        if last_day is None and recent:
            return cls()  # values without their position cannot be continued
        gas = data.get("gas_unit_confirmed")
        reason = data.get("reason")
        heat_source = data.get("heat_source")
        unit = data.get("gas_unit")
        beta6_kwh = "gas_unit" not in data and gas is True
        rebuild = data.get("rebuild")
        rebuild_rows: dict[str, dict[date, float]] = {}
        raw_rows = data.get("rebuild_rows")
        if isinstance(raw_rows, dict):
            for slug, rows in raw_rows.items():
                if isinstance(slug, str) and _known_row_slug(slug):
                    rebuild_rows[slug] = _day_map(rows, _number)
        offset = _number(data.get("offset_percent"))
        rebuild_reason = data.get("rebuild_reason")
        refused = data.get("hourly_refused")
        cost_slugs = tuple(COST_GROUPS)

        def prices(item: object) -> dict[str, float] | None:
            if not isinstance(item, dict):
                return None
            return {
                group: price
                for group in _PRICE_GROUPS
                if (price := valid_price(item.get(group))) is not None
            }

        hourly_days = data.get("hourly_days")
        return cls(
            mode=mode if mode in ("date", "entry") else None,
            switched=data.get("switched") is True,
            unsupported=data.get("unsupported") is True,
            firmware=fw if isinstance(fw := data.get("firmware"), str) else None,
            position=integer("position"),
            entries=integer("entries"),
            last_day=last_day,
            cursor=_day(data.get("cursor")),
            floor=_day(data.get("floor")),
            statistics_checked=data.get("statistics_checked") is True,
            heat_source=(
                heat_source if heat_source in ("electricity", "gas") else None
            ),
            heat_source_errors=integer("heat_source_errors") or 0,
            heat_source_unreadable_since=_when(
                data.get("heat_source_unreadable_since")
            ),
            base=_float_map(data.get("base")),
            recent=recent,
            active=_float_map(data.get("active")),
            digests=digests,
            gas_unit_confirmed=gas if isinstance(gas, bool) else None,
            gas_unit=(
                unit if unit in (*_GAS_UNITS, "other") else "kwh" if beta6_kwh else None
            ),
            gas_seen=data.get("gas_seen") is True,
            server_errors=integer("server_errors") or 0,
            # A state stored before the gas unit was kept (0.9.3-beta.6) has
            # the time of its last check but not the unit: the unit is read
            # again before any price, never taken as kWh until the next check.
            # Only its confirmed kWh is certain (set only for an answer that
            # read kWh) and is kept with the time of that check.
            gas_checked_at=(
                _when(data.get("gas_checked_at"))
                if "gas_unit" in data or beta6_kwh
                else None
            ),
            gas_unit_open_since=_when(data.get("gas_unit_open_since")),
            unsupported_since=_when(data.get("unsupported_since")),
            next_due=_when(data.get("next_due")),
            reason=reason if isinstance(reason, str) else None,
            cycles=integer("cycles") or 0,
            last_requests=integer("last_requests") or 0,
            imported_days=integer("imported_days") or 0,
            invalid_records=integer("invalid_records") or 0,
            records_seen=integer("records_seen") or 0,
            old_changes=integer("old_changes") or 0,
            first_day=_day(data.get("first_day")),
            caught_up=data.get("caught_up") is True,
            reloaded=data.get("reloaded") is True,
            rebuild=(
                cls.from_dict(rebuild, nested=True)
                if not nested and isinstance(rebuild, dict)
                else None
            ),
            rebuild_rows=rebuild_rows if not nested else {},
            rebuild_reason=(
                rebuild_reason if rebuild_reason in ("history", "offset") else None
            ),
            rebuilds=integer("rebuilds") or 0,
            offset_percent=offset if offset is not None and offset > 0 else 100.0,
            offset_invalid=data.get("offset_invalid") is True,
            prices=_day_map(data.get("prices"), prices),
            cost_base=_float_map(data.get("cost_base"), cost_slugs),
            cost_active=_float_map(data.get("cost_active"), cost_slugs),
            hourly=_day_map(data.get("hourly"), _hours),
            hourly_days={
                day
                for text in (hourly_days if isinstance(hourly_days, list) else ())
                if (day := _day(text)) is not None
            },
            hourly_refused=refused if isinstance(refused, str) else None,
            hourly_pages=integer("hourly_pages") or 0,
            hourly_mismatches=integer("hourly_mismatches") or 0,
            hourly_resume=_hourly_resume(data.get("hourly_resume")),
        )


def _hourly_resume(value: object) -> tuple[int, date] | None:
    """X96: a stored resume point of the hourly pages, else none."""
    if not isinstance(value, dict):
        return None
    page, day = value.get("page"), _day(value.get("day"))
    if (
        isinstance(page, bool)
        or not isinstance(page, int)
        or not 0 < page <= MAX_QUERY_POSITION
        or day is None
    ):
        return None
    return page, day


def _known_row_slug(slug: str) -> bool:
    """A statistic of the history, or the costs of one (P14.8)."""
    return slug in KEY_BY_SLUG or (
        slug.endswith(COST_SUFFIX) and slug.removesuffix(COST_SUFFIX) in COST_GROUPS
    )


# Statistic slug -> [(day start, value)]; a sum for energy, the mean for
# the temperature. A day start is a date (local midnight) or, for an hour
# of a day (P14.6), a naive local datetime at the top of that hour.
type Rows = dict[str, list[tuple[date, float]]]
# P14.8: the price per kWh of each group ("electricity", "fuel").
type Prices = Mapping[str, float]


def _digest(values: Mapping[str, float]) -> str:
    text = json.dumps(sorted(values.items()), separators=(",", ":"))
    return f"{zlib.crc32(text.encode()):08x}"


def cost_slug(slug: str) -> str:
    """The statistic of the costs of a value (P14.8)."""
    return f"{slug}{COST_SUFFIX}"


def merge(
    state: HistoryState,
    records: Iterable[DayRecord],
    today: date,
    prices: Prices | None = None,
) -> Rows:
    """Add the records of one answer and return the statistic rows to write.

    Only completed days count (never today), and none up to ``floor``; no
    day is too old (P14.2). A new day extends the sums; a known day of the
    last ``RECOMPUTE_DAYS`` days whose values changed recalculates the sums
    from that day; an older change is counted and left alone. Within one
    answer a later record of the same day wins. A statistic starts with its
    first value other than zero, gas in every unit (P14.1). A new day keeps
    the ``prices`` of its import for its costs (P14.8), unless a price of
    that day is kept already.
    """
    window_start = (
        state.last_day - timedelta(days=RECOMPUTE_DAYS - 1)
        if state.last_day is not None
        else None
    )
    incoming: dict[date, dict[str, float]] = {}
    for record in records:
        if record.day < today and (state.floor is None or record.day > state.floor):
            incoming[record.day] = day_values(record.values, state.offset_percent)
    changed_from: date | None = None
    for day, values in sorted(incoming.items()):
        if state.last_day is not None and day <= state.last_day:
            assert window_start is not None
            if day < window_start:
                known = state.digests.get(day)
                if known is not None and known != _digest(values):
                    state.old_changes += 1
                continue
            if state.recent.get(day) == values:
                continue
        if day not in state.recent:
            state.imported_days += 1
            if prices:
                # A price kept for this day before (a second reading) stays.
                state.prices.setdefault(day, dict(prices))
        state.recent[day] = values
        changed_from = day if changed_from is None else min(changed_from, day)
    if changed_from is None:
        return {}
    state.last_day = max(state.last_day or changed_from, max(state.recent))
    state.first_day = min(state.first_day or changed_from, min(state.recent))
    for day, values in sorted(state.recent.items()):
        for slug, value in values.items():
            key = KEY_BY_SLUG[slug]
            if value == 0:
                continue
            if key.kind == "gas":
                state.gas_seen = True
            start = max(day, changed_from)
            if slug not in state.active:
                state.active[slug] = _sum_before(state, slug, start)
            group = COST_GROUPS.get(slug)
            if (
                group is not None
                and slug not in state.cost_active
                and group in state.prices.get(day, {})
            ):
                state.cost_active[slug] = _cost_before(state, slug, start)
    rows = _rows(state, changed_from)
    _fold(state, today)
    return rows


def _sum_before(state: HistoryState, slug: str, day: date) -> float:
    """The sum of a statistic up to the day before ``day``."""
    return state.base.get(slug, 0.0) + sum(
        values.get(slug, 0.0) for when, values in state.recent.items() if when < day
    )


def _cost(state: HistoryState, slug: str, day: date, value: float) -> float:
    price = state.prices.get(day, {}).get(COST_GROUPS[slug])
    return value * price if price is not None else 0.0


def _cost_before(state: HistoryState, slug: str, day: date) -> float:
    """The costs of a value up to the day before ``day``."""
    return state.cost_base.get(slug, 0.0) + sum(
        _cost(state, slug, when, values.get(slug, 0.0))
        for when, values in state.recent.items()
        if when < day
    )


def _rows(state: HistoryState, start: date) -> Rows:
    rows: Rows = {}
    sums = {slug: _sum_before(state, slug, start) for slug in state.active}
    costs = {slug: _cost_before(state, slug, start) for slug in state.cost_active}
    for day, values in sorted(state.recent.items()):
        if day < start:
            continue
        for slug, value in values.items():
            if slug in state.cost_active:
                costs[slug] += _cost(state, slug, day, value)
                cost = round(costs[slug] - state.cost_active[slug], 6)
                if cost >= 0:
                    rows.setdefault(cost_slug(slug), []).append((day, cost))
            if slug not in state.active:
                continue
            kind = KEY_BY_SLUG[slug].kind
            if kind == "temperature":
                rows.setdefault(slug, []).append((day, value))
                continue
            sums[slug] += value
            total = round(sums[slug] - state.active[slug], 6)
            # A derived sum may go down (P14.3); any other never runs back.
            if total >= 0 or kind == "derived":
                rows.setdefault(slug, []).append((day, total))
    return rows


def _fold(state: HistoryState, today: date) -> None:
    """Move days older than the recalculation window into ``base``; keep a
    digest of each for ``DIGEST_DAYS``.

    Their prices and hours go, as does a price kept for a day the history no
    longer has: no day older than the window is written again by the
    running import (a second reading replaces the recorded rows, see
    ``rrc_energy_statistics``), so the store stays bounded.
    """
    assert state.last_day is not None
    window_start = state.last_day - timedelta(days=RECOMPUTE_DAYS - 1)
    for day in sorted(state.recent):
        if day >= window_start:
            break
        values = state.recent.pop(day)
        state.digests[day] = _digest(values)
        for slug, value in values.items():
            if slug in COST_GROUPS:
                cost = _cost(state, slug, day, value)
                state.cost_base[slug] = state.cost_base.get(slug, 0.0) + cost
            if KEY_BY_SLUG[slug].kind != "temperature":
                state.base[slug] = state.base.get(slug, 0.0) + value
        state.prices.pop(day, None)
        state.hourly.pop(day, None)
    for day in [day for day in state.prices if day < window_start]:
        del state.prices[day]
    state.hourly_days = {day for day in state.hourly_days if day >= window_start}
    oldest = today - timedelta(days=DIGEST_DAYS)
    for day in [day for day in state.digests if day < oldest]:
        del state.digests[day]


def continue_from(
    state: HistoryState, last_rows: Mapping[str, tuple[date, float | None]]
) -> None:
    """Go on from the statistics already recorded, for an empty state.

    ``last_rows`` holds the last recorded row of each statistic: its day and
    its sum (None for the temperature). Every sum continues from its row,
    and no day up to the newest of these rows is written again, so a lost or
    new import state neither runs a sum backwards nor counts a day twice.
    The costs go on from their rows the same way.
    """
    state.statistics_checked = True
    known = {slug: row for slug, row in last_rows.items() if _known_row_slug(slug)}
    if not known:
        return
    floor = max(day for day, _total in known.values())
    state.floor = floor
    state.last_day = floor
    for slug, (_day_of_row, total) in known.items():
        finite = total is not None and math.isfinite(total)
        amount = total if total is not None and finite else 0.0
        if slug.endswith(COST_SUFFIX) and slug not in KEY_BY_SLUG:
            name = slug.removesuffix(COST_SUFFIX)
            state.cost_base[name] = max(0.0, amount)
            state.cost_active[name] = 0.0
            continue
        kind = KEY_BY_SLUG[slug].kind
        if kind == "derived":
            state.base[slug] = amount
        elif kind != "temperature":
            state.base[slug] = max(0.0, amount)
        state.active[slug] = 0.0


def _hour_start(day: date, hour: int) -> datetime:
    return datetime.combine(day, time(hour))


def expand_hours(
    rows: Rows,
    state: HistoryState,
    recent: Mapping[date, Mapping[str, float]],
    prices: Mapping[date, Mapping[str, float]],
) -> Rows:
    """P14.6: the rows of every day written hour by hour, at each hour.

    A day whose stored hours add up to its daily value (within
    ``HOURLY_TOLERANCE``) gets a row at every hour of 0 to 23: the sum
    before the day plus its hours so far, the last one the day's sum. An
    hour the controller leaves out adds nothing. A day once written hour by
    hour whose hours are gone or no longer match gets the day's sum at every
    hour, so no earlier hourly row is left with an older sum. The costs
    follow the hours of their value at the day's price; a temperature is
    the mean of each hour.
    """
    result: Rows = {}
    for slug, items in rows.items():
        name = slug if slug in KEY_BY_SLUG else slug.removesuffix(COST_SUFFIX)
        out: list[tuple[date, float]] = []
        for day, total in items:
            if isinstance(day, datetime) or day not in state.hourly_days:
                out.append((day, total))
                continue
            hours = state.hourly.get(day, {}).get(name)
            out.extend(_day_hours(slug, name, day, total, hours, recent, prices))
        result[slug] = out
    return result


def _day_hours(
    slug: str,
    name: str,
    day: date,
    total: float,
    hours: Mapping[int, float] | None,
    recent: Mapping[date, Mapping[str, float]],
    prices: Mapping[date, Mapping[str, float]],
) -> list[tuple[date, float]]:
    kind = KEY_BY_SLUG[name].kind
    if kind == "temperature":
        if not hours:
            return [(day, total)]
        return [
            (_hour_start(day, hour), value) for hour, value in sorted(hours.items())
        ]
    daily = recent.get(day, {}).get(name)
    price = 1.0
    if slug != name:
        price = prices.get(day, {}).get(COST_GROUPS[name], 0.0)
    if (
        not hours
        or daily is None
        or abs(sum(hours.values()) - daily) > HOURLY_TOLERANCE
    ):
        return [(_hour_start(day, hour), total) for hour in range(24)]
    before = total - daily * price
    so_far = 0.0
    out: list[tuple[date, float]] = []
    for hour in range(24):
        so_far += hours.get(hour, 0.0) * price
        value = before + so_far
        if kind != "derived":
            value = min(max(value, before), total)
        out.append((_hour_start(day, hour), round(value, 6)))
    out[-1] = (out[-1][0], total)
    return out


class HistorySource(Protocol):
    """The reads of a cycle; each is one request.

    ``page`` reads the history without a query for an empty mapping and
    raises ``HistoryRefused`` for HTTP 400 or 404. ``hourly`` reads one page
    of the hourly values (P14.6), the first one without ``next``, and returns
    its records and the ``next`` of the answer (None at the end).
    """

    async def entries(self) -> int | None: ...

    async def page(self, query: Mapping[str, str | int]) -> list[object]: ...

    async def gas_unit(self) -> str | None: ...

    async def heat_source_type(self) -> str | None: ...

    async def hourly(self, after: int | None) -> tuple[list[object], int | None]: ...


@dataclass(slots=True)
class CycleResult:
    """What one cycle did, without values."""

    requests: int = 0
    reason: str | None = None
    retry_after: float | None = None
    # The next cycle may come later than the regular cadence.
    defer: timedelta | None = None


class _BudgetSpent(Exception):
    pass


class _HeatSourceUnknown(Exception):
    """An answer has older keys and the plant type could not be read yet."""


class _GasUnitOpen(Exception):
    """The gas unit was never read and answered with a server error."""


type _Call = Callable[..., Awaitable[object]]
type _Legacy = Callable[[list[object]], Awaitable[Legacy | None]]
type _Write = Callable[[Rows], Awaitable[None] | None]
# P14.2: writes the rows of a finished second reading in place of the
# recorded ones and returns, per statistic, the recorded sum before its
# first row (the rows have been written with it added).
type _Replace = Callable[[Rows], Awaitable[Mapping[str, float]]]


async def run_cycle(
    state: HistoryState,
    source: HistorySource,
    *,
    today: date,
    now: datetime,
    firmware: str | None,
    write: _Write,
    max_requests: int = MAX_REQUESTS,
    heat_source_type: str | None = None,
    offset: tuple[object, float | None, float | None] | None = None,
    prices: Prices | Callable[[str | None], Prices] | None = None,
    replace: _Replace | None = None,
) -> CycleResult:
    """Read new history days with at most ``max_requests`` requests.

    ``write`` gets the rows of every answer at once, so a failure later in
    the cycle keeps what was read before it. A refused query form switches
    once to the other form for the next cycle; a refused second form stops
    the reads until the firmware changes or seven days passed.

    ``heat_source_type`` is the plant type if already read; otherwise it is
    read once the first answer has an older key. An answer is only taken
    once the meaning of its older keys is known, so no value is lost or
    filed under the wrong statistic; a type answered with 5xx holds it for
    up to ``HEAT_SOURCE_WAIT``.

    ``offset`` is the reading of the correction factor (value, minimum,
    maximum); without a reading the factor applied last stays.
    ``prices`` is the price per kWh of electricity and fuel now, or a
    function of the gas unit token that gives it; it is asked once the gas
    unit of this cycle is known, so a fuel price follows that unit.

    Order of the reads: the new days first, then with what is left of the
    budget the second reading of the whole history, if one is due, then the
    hourly values (from firmware 5.3.0 on). The second reading runs once
    after the update on a plant that had imported before (U-32), and
    whenever the applied correction factor changes (U-35); a change while it
    runs starts it again from the first day. It stores its rows privately
    and only once it has reached the running day are they written, through
    ``replace``, in place of the recorded ones: never a half rewritten sum.
    The hourly values come last: they only refine days already imported,
    so they never hold up the new days or the second reading.
    """
    result = CycleResult()

    async def call[T](read: Callable[..., Awaitable[T]], *args: object) -> T:
        if result.requests >= max_requests:
            raise _BudgetSpent
        result.requests += 1
        return await read(*args)

    def hourly_write(rows: Rows) -> Awaitable[None] | None:
        # P14.6: a day written hour by hour is written hour by hour again.
        return write(expand_hours(rows, state, state.recent, state.prices))

    # VER-04: the plant type stayed unknown in this cycle after 5xx answers.
    unknown_type = False

    async def legacy_for(items: list[object]) -> Legacy | None:
        nonlocal unknown_type
        if not uses_legacy_keys(items):
            return None
        if heat_source_type is not None:
            state.heat_source = legacy_meaning(heat_source_type)
            state.heat_source_errors = 0
            state.heat_source_unreadable_since = None
        elif state.heat_source is None:
            if unknown_type:
                return None
            try:
                value = await call(source.heat_source_type)
            except ResourceError:
                value = None  # refused or missing: an unknown type
            except ServiceUnavailable, UnexpectedHttpStatus:
                # A 5xx may be a passing fault or a missing path (P31): the
                # answer waits on the controller, nothing of it is taken and
                # neither position nor cursor moves, and every cycle reads
                # the type again. Only after ``HEAT_SOURCE_WAIT`` (VER-04)
                # are the answers taken without their older keys, which are
                # then never guessed, and no type is stored, so the next
                # cycle still reads it again.
                state.heat_source_errors += 1
                since = state.heat_source_unreadable_since
                if since is None:
                    since = state.heat_source_unreadable_since = now
                if now - since < HEAT_SOURCE_WAIT:
                    raise _HeatSourceUnknown from None
                unknown_type = True
                return None
            state.heat_source_errors = 0
            state.heat_source_unreadable_since = None
            state.heat_source = legacy_meaning(value)
        return state.heat_source

    if firmware != state.firmware:
        # S10: another firmware may answer the other form; choose again.
        state.firmware = firmware
        state.mode = None
        state.switched = False
        state.unsupported = False
        state.unsupported_since = None
        state.heat_source = None
        state.heat_source_errors = 0
        state.heat_source_unreadable_since = None
    if state.unsupported:
        since = state.unsupported_since
        if since is None:
            # Stored before the time of the refusal was kept: the week
            # starts now.
            since = state.unsupported_since = now
        if now - since >= UNSUPPORTED_WAIT:
            # A week after both forms were refused the import begins once
            # more in the preferred form: the form it switched to (perhaps
            # after a passing outage) may be the one this firmware refuses
            # for good. Within the week it keeps the form it switched to.
            state.mode = None
            state.switched = False
            state.unsupported = False
            state.unsupported_since = None
    if state.mode is None:
        state.mode = preferred_mode(firmware)
    mode: Mode = state.mode
    state.cycles += 1
    state.reason = None
    old_changes = state.old_changes
    _check_offset(state, offset)
    if not state.reloaded:
        if state.last_day is None:
            state.reloaded = True  # a first filling reads the whole history
        elif state.rebuild is None:
            start_rebuild(state, "history")
    try:
        unit_open = False
        if (
            state.gas_checked_at is None
            or now - state.gas_checked_at >= GAS_UNIT_MAX_AGE
        ):
            try:
                state.gas_unit = gas_unit_token(await call(source.gas_unit))
            except ResourceError:
                state.gas_unit = None  # no gas unit: gas is still imported (P14.1)
            except ServiceUnavailable, UnexpectedHttpStatus:
                # Perhaps passing: the unit read before stays. Never read
                # yet, the unit is open: asked again in the next cycle.
                unit_open = state.gas_checked_at is None
            if not unit_open:
                state.gas_checked_at = now
                state.gas_unit_open_since = None
            state.gas_unit_confirmed = state.gas_unit == "kwh"
        if (
            unit_open
            and _priced_by_gas_unit(prices)
            and not is_heat_pump_only(heat_source_type)
        ):
            # The cycle reads no page: a day read now would keep its missing
            # gas price for good. Only after ``GAS_UNIT_WAIT`` are the days
            # taken without one, while the unit is still asked every cycle.
            # Where no price follows the unit (no gas price, or a hybrid
            # tariff per kWh), nothing waits: the unit would change no cost.
            # X54: nor on a heat pump alone, which burns no gas even when its
            # controller reports a gas price.
            since = state.gas_unit_open_since
            if since is None:
                since = state.gas_unit_open_since = now
            if now - since < GAS_UNIT_WAIT:
                raise _GasUnitOpen
        # An open unit prices no fuel that depends on it (as an unknown
        # unit): a missing cost rather than a price per m³ taken per kWh.
        current = (
            prices("other" if unit_open else state.gas_unit)
            if callable(prices)
            else prices
        )
        pages = _entry_pages if mode == "entry" else _date_pages
        await pages(state, source, call, legacy_for, today, hourly_write, current)
        if state.reason is None:
            state.caught_up = True
        await _reload(
            state, source, call, legacy_for, today, write, current, replace, now
        )
        await _hourly_pages(state, source, call, legacy_for, today, hourly_write)
        state.unsupported = False
        state.unsupported_since = None
        state.server_errors = 0
    except _BudgetSpent:
        state.server_errors = 0
        state.reason = "request_budget_reached"
    except _HeatSourceUnknown:
        state.server_errors = 0
        state.reason = "heat_source_type_unavailable"
    except _GasUnitOpen:
        state.reason = "gas_unit_open"
    except HistoryRefused:
        state.server_errors = 0
        _refused(state, mode, result, now)
    except SignInRateLimited as err:
        # P03-F2: the sign-in service's own pause holds the token back; no
        # limit of the heating cloud, whose pause neither starts nor grows.
        state.reason = "paused"
        if err.retry_after is not None:
            result.defer = timedelta(seconds=err.retry_after)
    except RateLimited as err:
        state.reason = "rate_limited"
        result.retry_after = err.retry_after
    except ServiceUnavailable as err:
        state.server_errors += 1
        if state.server_errors >= MAX_SERVER_ERROR_CYCLES:
            state.server_errors = 0
            _refused(state, mode, result, now)
        else:
            status = err.status
            state.reason = f"http_{status}" if status else "service_unavailable"
    except ResourceError as err:
        state.reason = f"http_{err.status}"
        result.defer = timedelta(hours=24)
    except PointTError as err:
        state.reason = _error_token(err)
    if state.reason is None and unknown_type:
        state.reason = "legacy_keys_ambiguous"
    if state.reason is None and state.old_changes > old_changes:
        state.reason = "history_change_outside_window"
    if state.reason is None and state.offset_invalid:
        state.reason = "offset_invalid"
    if state.reason is None and not state.active:
        # A cycle without an error that still has no statistic to import.
        state.reason = (
            "no_records"
            if state.records_seen == 0
            else "no_completed_days"
            if state.imported_days == 0
            else "all_series_empty"
        )
    state.last_requests = result.requests
    result.reason = state.reason
    return result


def _check_offset(
    state: HistoryState, offset: tuple[object, float | None, float | None] | None
) -> None:
    """P14.7 (U-35): a newly applied correction factor reads the whole
    history again; an invalid one changes nothing."""
    if offset is None:
        # No reading (yet): a factor that is briefly not read starts no
        # second reading; a plant without one keeps 100.
        return
    wanted, state.offset_invalid = applied_offset(*offset)
    if wanted is None or wanted == state.offset_percent:
        return
    state.offset_percent = wanted
    # Hours stored with the former factor no longer match their day.
    state.hourly.clear()
    if state.last_day is not None:
        start_rebuild(state, "offset")


def start_rebuild(state: HistoryState, reason: str) -> HistoryState:
    """Start (or start again) the second reading of the whole history.

    The days of the recalculation window keep the price of their import
    for their costs (P14.8); every older day costs the price of the day it
    is read again.
    """
    shadow = HistoryState(
        mode=state.mode,
        switched=state.switched,
        firmware=state.firmware,
        heat_source=state.heat_source,
        offset_percent=state.offset_percent,
        statistics_checked=True,
        reloaded=True,
        prices={day: dict(prices) for day, prices in state.prices.items()},
    )
    state.rebuild = shadow
    state.rebuild_rows = {}
    if state.rebuild_reason != "history" or reason == "history":
        state.rebuild_reason = reason
    return shadow


async def _reload(
    state: HistoryState,
    source: HistorySource,
    call: _Call,
    legacy_for: _Legacy,
    today: date,
    write: _Write,
    prices: Prices | None,
    replace: _Replace | None,
    now: datetime,
) -> None:
    """The second reading of this cycle; its own refusals and server errors
    end only the second reading and never change the running import.

    A refused form switches the second reading to the other form once; when
    that is refused too (also after server errors in
    ``MAX_SERVER_ERROR_CYCLES`` cycles in a row) it waits a week
    (``UNSUPPORTED_WAIT``) or for another firmware. A rate limit and the
    request budget end the cycle as before.
    """
    try:
        await _rebuild_pages(
            state, source, call, legacy_for, today, write, prices, replace, now
        )
    except HistoryRefused, ResourceError:
        # Refused, also the number of entries of the other form: only the
        # second reading is concerned.
        _reload_refused(state, now)
        return
    except ServiceUnavailable as err:
        shadow = state.rebuild
        assert shadow is not None
        shadow.server_errors += 1
        if shadow.server_errors >= MAX_SERVER_ERROR_CYCLES:
            _reload_refused(state, now)
        else:
            status = err.status
            state.reason = (
                f"reload_http_{status}" if status else "reload_service_unavailable"
            )
        return
    except _BudgetSpent:
        # The second reading went on: its server errors start anew.
        if state.rebuild is not None:
            state.rebuild.server_errors = 0
        raise


def _reload_refused(state: HistoryState, now: datetime) -> None:
    """The second reading's form was refused: switch it once, then wait."""
    shadow = state.rebuild
    assert shadow is not None
    shadow.server_errors = 0
    if shadow.switched or shadow.mode is None:
        shadow.unsupported = True
        shadow.unsupported_since = now
        state.reason = "reload_unsupported"
    else:
        shadow.mode = _other(shadow.mode)
        shadow.switched = True
        state.reason = "reload_form_switched"


async def _rebuild_pages(
    state: HistoryState,
    source: HistorySource,
    call: _Call,
    legacy_for: _Legacy,
    today: date,
    write: _Write,
    prices: Prices | None,
    replace: _Replace | None,
    now: datetime,
) -> None:
    """Go on with the second reading and finish it at the running day."""
    shadow = state.rebuild
    if shadow is None:
        return
    if (
        shadow.firmware != state.firmware
        or shadow.offset_percent != state.offset_percent
    ):
        # Another firmware or factor: what was read so far no longer fits.
        shadow = start_rebuild(state, state.rebuild_reason or "history")
    # A reason of the second reading belongs to its cycle; one of an earlier
    # cycle (also one stored before a restart) never holds it back.
    shadow.reason = None
    if shadow.unsupported:
        since = shadow.unsupported_since
        if since is None:
            # Stored before the wait was kept: the wait starts now.
            since = shadow.unsupported_since = now
        if now - since < UNSUPPORTED_WAIT:
            # Neither form answered the second reading on this firmware.
            if state.reason is None:
                state.reason = "reload_unsupported"
            return
        # A week later the second reading starts again in its first form
        # (that of the import): the form it switched to after a passing
        # outage may be the one this firmware refuses for good.
        shadow = start_rebuild(state, state.rebuild_reason or "history")
    staged = state.rebuild_rows

    def stage(rows: Rows) -> None:
        for slug, items in rows.items():
            target = staged.setdefault(slug, {})
            for day, value in items:
                target[day] = value

    pages = _entry_pages if shadow.mode == "entry" else _date_pages
    await pages(shadow, source, call, legacy_for, today, stage, prices)
    if shadow.reason is not None:
        # An unusable number of entries: the next cycle asks again. The
        # import names it unless it has a reason of its own.
        if state.reason is None:
            state.reason = "reload_" + shadow.reason.removeprefix("history_")
        return
    rows: Rows = {slug: sorted(items.items()) for slug, items in staged.items()}
    rows = expand_hours(rows, state, shadow.recent, shadow.prices)
    baselines: Mapping[str, float] = {}
    if replace is None:
        await _write(write, rows)
    else:
        baselines = await replace(rows)
    for slug, baseline in baselines.items():
        if slug in KEY_BY_SLUG:
            if KEY_BY_SLUG[slug].kind != "temperature":
                shadow.base[slug] = shadow.base.get(slug, 0.0) + baseline
        elif (name := slug.removesuffix(COST_SUFFIX)) in COST_GROUPS:
            shadow.cost_base[name] = shadow.cost_base.get(name, 0.0) + baseline
    _keep_recorded_sums(state, shadow)
    _adopt(state, shadow)


def _keep_recorded_sums(state: HistoryState, shadow: HistoryState) -> None:
    """A statistic imported before that the second reading did not find (its
    days are gone from the controller, or are zero there now) is not
    rewritten: it goes on from its recorded sum, like ``continue_from``, so
    it never runs backwards when it has a value again. The same for costs."""
    for slug, offset in state.active.items():
        kind = KEY_BY_SLUG[slug].kind
        if slug in shadow.active or kind == "temperature":
            continue
        total = _sum_before(state, slug, date.max) - offset
        shadow.base[slug] = total if kind == "derived" else max(0.0, total)
        shadow.active[slug] = 0.0
    for name, offset in state.cost_active.items():
        if name in shadow.cost_active:
            continue
        total = _cost_before(state, name, date.max) - offset
        shadow.cost_base[name] = max(0.0, total)
        shadow.cost_active[name] = 0.0


def _adopt(state: HistoryState, shadow: HistoryState) -> None:
    """The finished second reading becomes the import state."""
    state.base = shadow.base
    state.recent = shadow.recent
    state.active = shadow.active
    state.digests = shadow.digests
    state.prices = shadow.prices
    state.cost_base = shadow.cost_base
    state.cost_active = shadow.cost_active
    state.last_day = shadow.last_day
    state.first_day = shadow.first_day
    if shadow.mode == state.mode:
        # In another form the import keeps its own place in the history.
        state.cursor = shadow.cursor
        state.position = shadow.position
        state.entries = shadow.entries
    state.imported_days = shadow.imported_days
    state.gas_seen = state.gas_seen or shadow.gas_seen
    state.floor = None
    state.caught_up = True
    state.reloaded = True
    state.rebuild = None
    state.rebuild_rows = {}
    state.rebuild_reason = None
    state.rebuilds += 1


def _refused(
    state: HistoryState, mode: Mode, result: CycleResult, now: datetime
) -> None:
    """The chosen form was refused: switch once, then stop for a week from
    the first refusal of both forms (``UNSUPPORTED_WAIT``)."""
    if state.switched:
        state.unsupported = True
        if state.unsupported_since is None:
            state.unsupported_since = now
        state.reason = "history_unsupported"
        result.defer = state.unsupported_since + UNSUPPORTED_WAIT - now
    else:
        state.mode = _other(mode)
        state.switched = True
        state.reason = "history_form_switched"


def _priced_by_gas_unit(
    prices: Prices | Callable[[str | None], Prices] | None,
) -> bool:
    """Whether a price of this cycle depends on the gas unit: only a fuel
    price per unit of the selected gas unit does."""
    return callable(prices) and prices("kwh") != prices("other")


def _error_token(err: PointTError) -> str:
    name = type(err).__name__
    return re.sub(r"(?<!^)(?=[A-Z])", "_", name).lower()


async def _write(write: _Write, rows: Rows) -> None:
    if rows:
        pending = write(rows)
        if pending is not None:
            await pending


def _running(items: list[object], today: date) -> int | None:
    """The index of the first entry of the running day (or later), if any."""
    for index, item in enumerate(items):
        day = parse_day(item.get("d")) if isinstance(item, dict) else None
        if day is not None and day >= today:
            return index
    return None


async def _entry_pages(
    state: HistoryState,
    source: HistorySource,
    call: _Call,
    legacy_for: _Legacy,
    today: date,
    write: _Write,
    prices: Prices | None = None,
) -> None:
    """By entry (firmware before 5.3.0): ``?entry=N`` from index N on.

    A first filling starts at entry 0, the oldest day (P14.2). The entry of
    the last known day is read again first. It shows whether the indices
    moved: a full history keeps its number of entries and drops its oldest
    day, so the same index then holds a later day; the reads step back
    until they reach the last known day. The running day is never passed:
    its entry is read again by the next cycle.
    """
    entries = await call(source.entries)
    if not isinstance(entries, int) or isinstance(entries, bool) or entries < 0:
        state.reason = "history_entries_invalid"
        return
    position = state.position
    if position is None:
        start = 0
    elif entries < position:
        # The counter went back (reset): read again from the last known day
        # on; days already imported are recognised by their date.
        behind = (today - state.last_day).days + 1 if state.last_day else 0
        start = max(0, entries - behind - 1) if state.last_day else 0
    elif state.last_day is not None and position > 0:
        start = position - 1
    else:
        start = position
    state.entries = entries
    aligning = state.last_day is not None
    while start < entries:
        items = await call(source.page, {"entry": start})
        assert isinstance(items, list)
        if not items:
            break
        records, invalid = parse_records(items, await legacy_for(items))
        first = min((record.day for record in records), default=None)
        last_day = state.last_day
        if (
            aligning
            and start > 0
            and last_day is not None
            and first is not None
            and first > last_day
        ):
            # The entries moved: step back by the days in between (with
            # gaps that reaches back further, which costs no data).
            start = max(0, start - (first - last_day).days)
            continue
        aligning = False
        state.invalid_records += invalid
        state.records_seen += len(records)
        await _write(write, merge(state, records, today, prices))
        if (running := _running(items, today)) is not None:
            state.position = start + running
            return
        start += len(items)
        state.position = start


async def _date_pages(
    state: HistoryState,
    source: HistorySource,
    call: _Call,
    legacy_for: _Legacy,
    today: date,
    write: _Write,
    prices: Prices | None = None,
) -> None:
    """By date (firmware 5.3.0 and later).

    Without a known day the first answer comes without a query (the oldest
    days); after that every query names a day the controller is known to
    have, so a day without a record never stops the import. A first filling
    goes on page by page from the oldest day, over as many cycles as it
    takes (P14.2). If the known day is gone (the history started again), the
    reads begin anew without a query; days already imported are recognised
    by their date.
    """
    anchor = state.cursor or state.last_day
    probed = False
    while True:
        query: dict[str, str | int]
        if anchor is None:
            if probed:
                return
            probed = True
            kind, query = "start", {}
        else:
            kind, query = "known", {"date": anchor.isoformat()}
        items = await call(source.page, query)
        assert isinstance(items, list)
        records, invalid = parse_records(items, await legacy_for(items))
        newest = max(
            (record.day for record in records if record.day < today), default=None
        )
        progressed = newest is not None and (anchor is None or newest > anchor)
        state.invalid_records += invalid
        state.records_seen += len(records)
        await _write(write, merge(state, records, today, prices))
        if progressed:
            assert newest is not None
            anchor = state.cursor = newest
            if _running(items, today) is not None:
                return  # the answer reached the running day
            continue
        if (
            kind == "known"
            and not probed
            and all(record.day != anchor for record in records)
        ):
            anchor = None  # the known day is gone: start again
            continue
        return


def _hour(value: object) -> int | None:
    """The hour ``h`` of an hourly record, sent as text ("0" to "23")."""
    if isinstance(value, bool):
        return None
    if isinstance(value, str) and value.strip().isdigit():
        try:
            value = int(value.strip())
        except ValueError:  # P84: a superscript digit, more digits than int() reads
            return None
    if isinstance(value, int) and 0 <= value <= 23:
        return value
    return None


async def _hourly_pages(
    state: HistoryState,
    source: HistorySource,
    call: _Call,
    legacy_for: _Legacy,
    today: date,
    write: _Write,
) -> None:
    """P14.6: the hourly values of the last days, at most once a cycle.

    Only from firmware 5.3.0 on and once the history has days; HTTP 400 or
    404 stops them until the firmware changes, another error only for this
    cycle (it never counts against the history). The pages follow ``next``
    until an answer has none. A completed day whose hours of a value add up
    to its daily value is written hour by hour; otherwise it stays one row
    and counts as a mismatch of this read. If the budget ends between two
    pages, the days read so far are taken except the last one, whose hours
    may go on on the next page. X96: the next cycle goes on at the page that
    day began on and takes the days from it on, so the days on later pages
    get their hours too; after the last page the next cycle starts again at
    the first. X127: a refused resume page is no refusal of the hourly
    values; the pages start again at the first in the same cycle.
    """
    state.hourly_pages = 0
    state.hourly_mismatches = 0
    version = firmware_version(state.firmware)
    if (
        version is None
        or version < HOURLY_FIRMWARE
        or state.hourly_refused == state.firmware
        or state.last_day is None
    ):
        return
    read: dict[date, dict[str, dict[int, float]]] = {}
    after: int | None = None
    # A day before the resume day ended on an earlier page: never taken in part.
    from_day: date | None = None
    # X127: whether the next request asks for the stored resume page.
    resuming = state.hourly_resume is not None
    if state.hourly_resume is not None:
        after, from_day = state.hourly_resume
    first_page: dict[date, int | None] = {}
    seen_pages: set[int] = set()
    spent = False
    while True:
        page = after
        try:
            answer = await call(source.hourly, after)
        except _BudgetSpent:
            if not read:
                raise
            spent = True
            last = max(read)
            del read[last]
            begun = first_page[last]
            state.hourly_resume = (begun, last) if begun is not None else None
            break
        except HistoryRefused, ResourceError:
            state.hourly_resume = None
            if resuming:
                # X127: a refused resume page may be one the controller no
                # longer has (its pages moved on); the resume point goes and
                # the pages start again at the first. Only a refusal of a
                # page this cycle was led to stops them until the firmware
                # changes.
                resuming = False
                after = from_day = None
                continue
            state.hourly_refused = state.firmware
            return
        except ServiceUnavailable, UnexpectedHttpStatus:
            return  # perhaps passing; the next cycle asks again
        assert isinstance(answer, tuple)
        resuming = False
        items, after = answer
        state.hourly_pages += 1
        legacy = await legacy_for(items)
        for item in items:
            record = _record(item, legacy)
            hour = _hour(item.get("h")) if isinstance(item, dict) else None
            if (
                record is None
                or hour is None
                or record.day >= today
                or (from_day is not None and record.day < from_day)
            ):
                continue
            first_page.setdefault(record.day, page)
            values = day_values(record.values, state.offset_percent)
            for slug, value in values.items():
                read.setdefault(record.day, {}).setdefault(slug, {})[hour] = value
        if after is None or after in seen_pages:
            state.hourly_resume = None
            break
        seen_pages.add(after)
    changed_from: date | None = None
    for day, slugs in sorted(read.items()):
        daily = state.recent.get(day)
        if daily is None:
            continue
        accepted: dict[str, dict[int, float]] = {}
        mismatch = False
        for slug, hours in slugs.items():
            kind = KEY_BY_SLUG[slug].kind
            # A temperature is a mean: its hours never add up to the day.
            matches = slug in daily and (
                abs(sum(hours.values()) - daily[slug]) <= HOURLY_TOLERANCE
            )
            if kind == "temperature" or matches:
                accepted[slug] = hours
            elif daily.get(slug):
                mismatch = True
        if mismatch:
            state.hourly_mismatches += 1
        if not accepted or state.hourly.get(day) == accepted:
            continue
        state.hourly[day] = accepted
        state.hourly_days.add(day)
        changed_from = day if changed_from is None else min(changed_from, day)
    if changed_from is not None:
        await _write(write, _rows(state, changed_from))
    if spent:
        raise _BudgetSpent
