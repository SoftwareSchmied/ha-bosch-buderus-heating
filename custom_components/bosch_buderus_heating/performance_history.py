"""Heat and electricity per day and mode, for the performance factors.

A performance factor is the heat a heat pump produced in a period divided
by the electricity (compressor plus heater) it used. The periods: today,
yesterday, this and the previous month, this and the previous year, and
since commissioning; each for heating, hot water and in total.

Where the values come from:

* Since commissioning: the device's own counters, as they are now.
* The other periods stay unknown after a start until the history (the
  recordings and the counters' statistics) was read once, so a month or a
  year never shows the value of today alone.
* Today: the counters now minus the counters at midnight. The midnight
  reading is the last reading before midnight while Home Assistant runs, of
  each mode on its own (at most ``ROLL_GAP`` before midnight); after a
  start during the day, and for a mode not read in that time, it is the
  counters' long-term statistic at midnight. Without either, today stays
  unknown until the next midnight.
* Earlier days: the heat and the electricity of a day always come from the
  same source (P77): the counters' long-term statistics where they have
  both, else the plant's own recordings (``recordings``) where they have
  both. The counters are complete and net the defrost; the plant leaves
  hours with negative energy (a defrost that takes heat back from the hot
  water) out of its hourly recording, so its hot water is too high there,
  and a day the plant recorded only partly (off or not reachable) is no
  day of the recordings at all. Only where neither has both, each comes
  from where it is. Months without all of their days take the plant's
  month value; so does a finished month with a day whose heat is not from
  the counters (P87), as the plant nets the defrost in its month value
  only. Until that value is confirmed (the first days of the next month)
  or without one, such a month sums its days and names them
  (``defrost_not_netted_days``); so does a month with a day the plant
  recorded only partly that the counters have.
* A hybrid system's heat pump (modes ``hp:*``): its own recordings under its
  heat source (heat and compressor, all modes) first, its counters'
  statistics only where those are missing; also in pairs.

A boiler (P14.4, ``boiler_efficiency``): once a boiler efficiency sensor
asks for it (``track_boiler``), the heat, the fuel (the burner), the
boiler's auxiliary electricity and the solar heat of every mode are kept the
same way (``boiler_value``): the recordings first, the counters'
statistics where they are missing, today from the counters. A day counts
when its heat and its fuel are known.

A day without counter statistics (Home Assistant off) puts its energy into
the change of the next day; where the recordings fill such a day, the
counters of the days next to it do not count (no energy twice).

The counters' change includes the dips while the heat pump defrosts (the
heat taken back from the water), so the defrost is netted. Days with no
value from any source count as ``missing_days``; days before the first
known day are no part of the history.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta, tzinfo
from enum import StrEnum
from typing import TYPE_CHECKING, Any, Final

from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.event import async_call_later, async_track_time_change
from homeassistant.util import dt as dt_util
from homeassistant.util.hass_dict import HassKey

from .burner_share import burner_share
from .const import DOMAIN
from .counter_drop import DropHold, large_drop
from .derived_inputs import energy_part, read
from .derived_store import derived_store
from .energy_contracts import compressor_is_electricity
from .log_helpers import log_failure
from .performance import (
    COLLECTIONS,
    HP_MODES,
    HP_PREFIX,
    MODES,
    CounterReading,
    heat_pump_path,
    heat_pump_root,
    is_heat_pump_mode,
    lifetime,
    ratio,
)

if TYPE_CHECKING:
    from .coordinator import BoschBuderusDataUpdateCoordinator
    from .recordings import RecordingsView

_LOGGER = logging.getLogger(__name__)

HEAT: Final = "heat"
ELECTRICITY: Final = "electricity"
QUANTITIES: Final = (HEAT, ELECTRICITY)
COUNTERS: Final = "counters"
# P15.1: a hybrid system's heat pump without counters of its own: its
# factors come from its own recordings only (``heat_pump_recordings``).
HEAT_PUMP_RECORDINGS: Final = "heat_pump_recordings"
# Today and since commissioning need counters such a heat pump does not have.
HEAT_PUMP_RECORDINGS_ONLY: Final = "heat_pump_recordings_only"
LOCAL_RECORDING: Final = "local_recording"
CLOUD_RECORDING: Final = "cloud_recording"
MIXED_RECORDING: Final = "local_and_cloud_recording"
# The recordings' measure keys per mode.
RECORDING_KEYS: Final = {
    (mode, quantity): (f"{mode}_heat" if quantity == HEAT else f"{mode}_electricity")
    for mode in MODES
    for quantity in QUANTITIES
}
# P14.4: the quantities of a boiler's efficiency (``boiler_value``). The heat
# is kept apart from the heat pump's ``HEAT``: here the recordings come first
# for every mode, like the burner they are divided by.
BOILER_HEAT: Final = "boiler_heat"
FUEL: Final = "fuel"
AUXILIARY: Final = "auxiliary"
SOLAR: Final = "solar"
BOILER_QUANTITIES: Final = (BOILER_HEAT, FUEL, AUXILIARY, SOLAR)
# The part of a collection behind each of them.
BOILER_PARTS: Final = {
    BOILER_HEAT: "outputProduced",
    FUEL: "burner",
    AUXILIARY: "electricity",
    SOLAR: "solar",
}
# The plant records solar heat for the total only.
BOILER_ITEMS: Final = tuple(
    (mode, quantity)
    for mode in MODES
    for quantity in BOILER_QUANTITIES
    if quantity != SOLAR or mode == "total"
)
# The recordings' measure keys of each item.
_BOILER_KINDS: Final = {BOILER_HEAT: "heat", FUEL: "burner", AUXILIARY: "electricity"}
BOILER_RECORDING_KEYS: Final = {
    (mode, quantity): (
        "solar" if quantity == SOLAR else f"{mode}_{_BOILER_KINDS[quantity]}"
    )
    for mode, quantity in BOILER_ITEMS
}
# The integration's own counter entities (unique ID after ``<gateway>:``),
# the first registered one counts.
_COUNTER_PATH: Final = {
    "total": "totalConsumption",
    "ch": "chConsumption",
    "dhw": "dhwConsumption",
}
_LEGACY: Final = {
    ("total", HEAT): "gateway:total_heat_produced",
    ("ch", HEAT): "gateway:heating_heat_produced",
    ("dhw", HEAT): "gateway:hot_water_heat_produced",
    ("total", ELECTRICITY): "gateway:total_electricity",
    ("ch", ELECTRICITY): "gateway:heating_electricity",
    ("dhw", ELECTRICITY): "gateway:hot_water_electricity",
}
START_DELAY: Final = 120.0
REFRESH_MINUTE: Final = 25
# The last reading before midnight is the next day's start when it is at
# most this old at the first reading after midnight; X98: per mode (and per
# boiler quantity), a mode read longer ago takes the statistic at midnight.
ROLL_GAP: Final = timedelta(minutes=30)
MIDNIGHT: Final = "midnight"
STATISTICS: Final = "statistics"
# X98: some modes from their last readings, the others from the statistic.
MIDNIGHT_AND_STATISTICS: Final = "midnight_and_statistics"
# Unchanged readings are saved at most this often (their time only).
SAVE_UNCHANGED: Final = timedelta(minutes=1)
# Days whose counter statistics are read again every hour.
RECENT_DAYS: Final = 3
_ENERGY_UNITS: Final = {"energy": "kWh"}
_ENGINES: HassKey[dict[tuple[str, str], PerformanceHistory]] = HassKey(
    f"{DOMAIN}_performance"
)


class Period(StrEnum):
    TODAY = "today"
    YESTERDAY = "yesterday"
    CURRENT_MONTH = "current_month"
    PREVIOUS_MONTH = "previous_month"
    CURRENT_YEAR = "current_year"
    PREVIOUS_YEAR = "previous_year"
    SINCE_COMMISSIONING = "since_commissioning"


@dataclass(frozen=True, slots=True)
class Amount:
    kwh: float
    source: str


@dataclass(frozen=True, slots=True)
class PeriodResult:
    """Heat and electricity of a period (``end`` excluded) and where they
    came from. ``start``/``end`` are ``None`` since commissioning."""

    start: date | None
    end: date | None
    heat: float
    electricity: float
    heat_sources: frozenset[str]
    electricity_sources: frozenset[str]
    days: int
    missing_days: int
    first_day: date | None = None
    # P87: days of finished months whose heat came from the plant's daily
    # recordings, which leave a defrost out, because the plant's month value
    # (which nets it) was not confirmed (yet).
    defrost_not_netted_days: int = 0

    @property
    def ratio(self) -> float | None:
        return ratio(self.heat, self.electricity)


@dataclass(frozen=True, slots=True)
class BoilerPeriodResult:
    """A boiler's quantities of a period (``end`` excluded), in kWh, only
    those with a value, and where each came from (P14.4)."""

    start: date
    end: date
    amounts: dict[str, float]
    sources: dict[str, frozenset[str]]
    days: int
    missing_days: int
    first_day: date | None = None


def source_text(sources: Iterable[str]) -> str:
    return "+".join(sorted(set(sources)))


def _recording_source(source: str) -> str:
    if source == "local":
        return LOCAL_RECORDING
    if source == "cloud":
        return CLOUD_RECORDING
    return MIXED_RECORDING


def _boiler_items(raw: object) -> dict[tuple[str, str], float]:
    """A saved row of a boiler's readings (``"total:fuel": 12.5``)."""
    found: dict[tuple[str, str], float] = {}
    for key, value in dict(raw or {}).items():  # type: ignore[call-overload]
        mode, _, quantity = str(key).partition(":")
        if (mode, quantity) in BOILER_RECORDING_KEYS:
            found[(mode, quantity)] = float(value)
    return found


def _when(stamp: object) -> datetime | None:
    """A saved reading time (UTC seconds), or None."""
    if isinstance(stamp, bool) or not isinstance(stamp, int | float):
        return None
    try:
        return datetime.fromtimestamp(float(stamp), UTC)
    except OverflowError, OSError, ValueError:
        return None


def month_start(day: date) -> date:
    return day.replace(day=1)


def add_months(day: date, months: int) -> date:
    index = day.year * 12 + day.month - 1 + months
    return date(index // 12, index % 12 + 1, 1)


def bounds(period: Period, today: date) -> tuple[date, date]:
    """First day and the day after the last day of a period."""
    if period is Period.TODAY:
        return today, today + timedelta(days=1)
    if period is Period.YESTERDAY:
        return today - timedelta(days=1), today
    if period is Period.CURRENT_MONTH:
        return month_start(today), add_months(today, 1)
    if period is Period.PREVIOUS_MONTH:
        return add_months(today, -1), month_start(today)
    if period is Period.CURRENT_YEAR:
        return date(today.year, 1, 1), date(today.year + 1, 1, 1)
    return date(today.year - 1, 1, 1), date(today.year, 1, 1)


def history_start(today: date) -> date:
    """The first day any period may need: 1 January of the previous year."""
    return date(today.year - 1, 1, 1)


def local_midnight(day: date, zone: tzinfo) -> datetime:
    return datetime.combine(day, time(0), tzinfo=zone)


class PerformanceHistory:
    """The days, months and today's start of one gateway's counters."""

    def __init__(
        self, hass: HomeAssistant, coordinator: BoschBuderusDataUpdateCoordinator
    ) -> None:
        self.hass = hass
        self.coordinator = coordinator
        self.gateway_id = coordinator.gateway.gateway_id
        self._store = derived_store(hass)
        self._recorded: dict[tuple[str, str], dict[date, Amount]] = {}
        self._recorded_months: dict[tuple[str, str], dict[date, Amount]] = {}
        # Today's recorded hours of a heat pump's modes (``_today_recorded``).
        self._recorded_today: dict[tuple[str, str], Amount] = {}
        # P77: confirmed recorded days left out as recorded only partly.
        self._incomplete: dict[tuple[str, str], int] = {}
        # P87: those days themselves.
        self._incomplete_days: dict[tuple[str, str], set[date]] = {}
        self._counted: dict[tuple[str, str], dict[date, float]] = {}
        # First and last counted day per counter (``_counted_amount``).
        self._counted_span: dict[tuple[str, str], tuple[date, date]] = {}
        self.counter_entities: dict[tuple[str, str], str] = {}
        self._live: dict[str, CounterReading] = {}
        # X98: when each mode's (and boiler quantity's) reading was taken.
        self._live_at: dict[str, datetime] = {}
        self._boiler_live_at: dict[tuple[str, str], datetime] = {}
        self._last_at: datetime | None = None
        self._saved_at: datetime | None = None
        # A single collection reading far below the last one (an outlier)
        # waits for a later reading before it counts.
        self._drops = DropHold()
        self._baseline_day: date | None = None
        self._baseline: dict[str, tuple[float, float]] = {}
        self._baseline_method: str | None = None
        # The first day of a counter's statistics: incomplete, never used.
        self._partial_first: dict[tuple[str, str], date] = {}
        # P14.4: a boiler's quantities, once asked for (``track_boiler``): the
        # current counter readings and the start of the day, per mode and
        # quantity.
        self.boiler = False
        self._boiler_live: dict[tuple[str, str], float] = {}
        self._boiler_baseline: dict[tuple[str, str], float] = {}
        self._boiler_acquired = False
        # How the last search for the counters at midnight ended.
        self._lookup: str | None = None
        self._listeners: list[Callable[[], None]] = []
        self._timers: list[CALLBACK_TYPE] = []
        self._view: RecordingsView | None = None
        self._unsubscribe: list[Callable[[], None]] = []
        self._full_done = False
        self._first: dict[str, date | None] = {}
        self.stopped = False
        self.loaded = False
        # Whether the recordings and the counters' statistics were read once
        # since the start; until then only today's counters are known.
        self.history_read = False
        self.report: dict[str, Any] = {}

    @property
    def _key(self) -> str:
        return f"{self.gateway_id}:performance:today"

    # ------------------------------------------------------------ lifecycle
    async def async_start(self, *, schedule: bool = True) -> None:
        await self._store.async_load()
        if not self.loaded:
            self._restore(self._store.get(self._key))
            self.loaded = True
        if schedule and not self.stopped:
            self._timers.append(
                async_call_later(self.hass, START_DELAY, self._due_start)
            )
            self._timers.append(
                async_track_time_change(
                    self.hass, self._due_hourly, minute=REFRESH_MINUTE, second=0
                )
            )

    @callback
    def _due_start(self, _now: datetime) -> None:
        self._background(full=True)

    @callback
    def _due_hourly(self, _now: datetime) -> None:
        self._background(full=not self._full_done)

    def _background(self, *, full: bool) -> None:
        if self.stopped:
            return
        self.hass.async_create_background_task(
            self.async_refresh(full=full), "bosch_buderus_heating_performance"
        )

    @callback
    def stop(self) -> None:
        self.stopped = True
        for cancel in self._timers:
            cancel()
        self._timers.clear()
        for release in self._unsubscribe:
            release()
        self._unsubscribe.clear()
        self._view = None
        # Its entry is unloaded: let go of the coordinator and all it read (a
        # new start makes a new history). Kept, every removed or disabled
        # entry held its last coordinator until Home Assistant restarted.
        engines = self.hass.data.get(_ENGINES, {})
        for key, engine in tuple(engines.items()):
            if engine is self:
                del engines[key]

    @callback
    def track_boiler(self) -> None:
        """Keep a boiler's quantities from now on (P14.4): its recordings are
        read every hour, and the next refresh reads the whole history."""
        if self.boiler:
            return
        self.boiler = True
        self._full_done = False
        self._first.clear()
        self._acquire_boiler()

    def _acquire_boiler(self) -> None:
        view = self._view
        if view is None or not self.boiler or self._boiler_acquired:
            return
        self._boiler_acquired = True
        self._unsubscribe.append(
            view.acquire(sorted(set(BOILER_RECORDING_KEYS.values())))
        )

    def add_listener(self, listener: Callable[[], None]) -> Callable[[], None]:
        self._listeners.append(listener)

        def remove() -> None:
            if listener in self._listeners:
                self._listeners.remove(listener)

        return remove

    def _notify(self) -> None:
        for listener in list(self._listeners):
            listener()

    # ---------------------------------------------------------- persistence
    def _restore(self, row: dict[str, Any] | None) -> None:
        if row is None:
            return
        try:
            day = date.fromisoformat(str(row.get("day")))
            self._baseline = {
                mode: (float(pair[0]), float(pair[1]))
                for mode, pair in dict(row.get("baseline") or {}).items()
                if mode in MODES or mode in HP_MODES
            }
            self._baseline_day = day
            method = row.get("method")
            self._baseline_method = method if isinstance(method, str) else None
            last_at = row.get("last_at")
            if isinstance(last_at, int | float):
                self._last_at = datetime.fromtimestamp(float(last_at), UTC)
            for mode, pair in dict(row.get("last") or {}).items():
                if mode in MODES or mode in HP_MODES:
                    self._live[mode] = CounterReading(
                        float(pair[0]), float(pair[1]), "restored"
                    )
            self._boiler_baseline = _boiler_items(row.get("boiler_baseline"))
            self._boiler_live = _boiler_items(row.get("boiler_last"))
            # X98: rows of older versions have no times per mode; their
            # modes count as read at ``last_at``.
            self._live_at = {
                mode: when
                for mode, stamp in dict(row.get("last_times") or {}).items()
                if mode in self._live and (when := _when(stamp)) is not None
            }
            self._boiler_live_at = {
                item: when
                for item, stamp in _boiler_items(row.get("boiler_times")).items()
                if item in self._boiler_live and (when := _when(stamp)) is not None
            }
            if self._last_at is not None:
                for mode in self._live:
                    self._live_at.setdefault(mode, self._last_at)
                for item in self._boiler_live:
                    self._boiler_live_at.setdefault(item, self._last_at)
        except TypeError, ValueError, IndexError:
            self._baseline, self._baseline_day, self._live = {}, None, {}
            self._boiler_baseline, self._boiler_live = {}, {}
            self._live_at, self._boiler_live_at = {}, {}
            self._last_at = None

    def _save(self) -> None:
        if self._baseline_day is None:
            return
        row: dict[str, Any] = {
            "day": self._baseline_day.isoformat(),
            "baseline": {
                mode: [round(heat, 4), round(power, 4)]
                for mode, (heat, power) in self._baseline.items()
            },
            "method": self._baseline_method,
            "last_at": self._last_at.timestamp() if self._last_at else None,
            "last": {
                mode: [round(item.heat, 4), round(item.electricity, 4)]
                for mode, item in self._live.items()
            },
            "last_times": {
                mode: when.timestamp() for mode, when in self._live_at.items()
            },
        }
        if self._boiler_baseline or self._boiler_live:
            row["boiler_baseline"] = {
                f"{mode}:{quantity}": round(value, 4)
                for (mode, quantity), value in self._boiler_baseline.items()
            }
            row["boiler_last"] = {
                f"{mode}:{quantity}": round(value, 4)
                for (mode, quantity), value in self._boiler_live.items()
            }
            row["boiler_times"] = {
                f"{mode}:{quantity}": when.timestamp()
                for (mode, quantity), when in self._boiler_live_at.items()
            }
        self._store.set(self._key, row)

    # ------------------------------------------------------------ today
    def _zone(self) -> tzinfo:
        return dt_util.get_default_time_zone()

    def today(self, now: datetime | None = None) -> date:
        return (now or dt_util.utcnow()).astimezone(self._zone()).date()

    @callback
    def sync(self, now: datetime | None = None) -> None:
        """Take the counters' current readings; at the first reading of a
        day the start of the day is set."""
        if not self.loaded:
            return
        now = now or dt_util.utcnow()
        readings = {
            mode: reading
            for mode in (*MODES, *self._heat_pump_modes())
            if (reading := lifetime(self.coordinator, mode)) is not None
            and not self._outlier(mode, reading)
        }
        boiler, boiler_at = self._boiler_readings()
        if not readings and not boiler:
            return
        today = self.today(now)
        lookup = False
        if self._baseline_day != today:
            lookup = self._roll(today, now)
        elif readings == self._live and boiler == self._boiler_live:
            # Unchanged (the heat pump stands still): still a reading at this
            # time, so the next midnight starts the day from it; saved at
            # most once a minute.
            self._last_at = now
            self._note_times(readings, boiler_at, now)
            if self._saved_at is None or now - self._saved_at >= SAVE_UNCHANGED:
                self._saved_at = now
                self._save()
            return
        self._live.update(readings)
        self._boiler_live.update(boiler)
        self._note_times(readings, boiler_at, now)
        self._last_at = self._saved_at = now
        self._save()
        if lookup and not self.stopped:
            # The other modes take the counters' statistic at midnight. Started
            # only after this reading is noted: the lookup starts at once and
            # checks which modes read today still lack their start.
            self.hass.async_create_background_task(
                self._async_statistics_baseline(today),
                "bosch_buderus_heating_performance_baseline",
            )

    def _note_times(
        self,
        readings: dict[str, CounterReading],
        boiler_at: dict[tuple[str, str], datetime | None],
        now: datetime,
    ) -> None:
        """X98: when each mode taken now was read (its reading time)."""
        for mode, reading in readings.items():
            self._live_at[mode] = reading.observed_at or now
        for item, when in boiler_at.items():
            self._boiler_live_at[item] = when or now

    def _boiler_readings(
        self,
    ) -> tuple[dict[tuple[str, str], float], dict[tuple[str, str], datetime | None]]:
        """A boiler's current counter readings (P14.4), while tracked, and
        their reading times; a large drop waits like the heat pump's."""
        if not self.boiler:
            return {}, {}
        found: dict[tuple[str, str], float] = {}
        times: dict[tuple[str, str], datetime | None] = {}
        for mode in MODES:
            reading = read(self.coordinator, COLLECTIONS[mode])
            if reading is None:
                continue
            for quantity in self._boiler_quantities(mode):
                value = energy_part(reading, BOILER_PARTS[quantity])
                if value is None:
                    continue
                previous = self._boiler_live.get((mode, quantity))
                dropped = previous is not None and large_drop(value, previous)
                if self._drops.held(
                    f"boiler:{mode}:{quantity}", dropped, reading.observed_at
                ):
                    continue
                found[(mode, quantity)] = value
                times[(mode, quantity)] = reading.observed_at
        return found, times

    def _heat_pump_source(self) -> str | None:
        """The heat source of a hybrid system's heat pump: the one with
        counters of its own, else (no such counters) the heat source a hybrid
        system's heat pump keeps its own recordings under (``hs2``)."""
        root = heat_pump_root(self.coordinator, current=False) or heat_pump_root(
            self.coordinator
        )
        if root is not None:
            return root.rpartition("/")[2]
        from .recordings.gating import heat_pump_source, heat_pump_source_basis

        if heat_pump_source_basis(self.coordinator) != "plant_kind":
            return None
        return heat_pump_source(self.coordinator)

    def heat_pump_recordings(self, mode: str) -> str | None:
        """The heat source whose own recordings of the mode (heat and its
        compressor) have answered, for a hybrid system's heat pump without
        counters of its own (P15.1); None otherwise."""
        view = self._view
        if view is None or not view.loaded or not self._heat_pump_modes():
            return None
        from .recordings.gating import heat_pump_source, heat_pump_source_basis

        if heat_pump_source_basis(self.coordinator) != "plant_kind":
            return None
        source = heat_pump_source(self.coordinator)
        if source is None:
            return None
        keys = set(view.measure_keys())
        if {f"{source}_{mode}_{quantity}" for quantity in QUANTITIES} <= keys:
            return source
        return None

    def _heat_pump_recording_keys(self) -> dict[tuple[str, str], str]:
        """The heat pump's own recordings per mode and quantity (``hs2_total_heat``,
        ``hs2_total_electricity`` …), while its modes are tracked."""
        if not self._heat_pump_modes():
            return {}
        source = self._heat_pump_source()
        if source is None:
            return {}
        return {
            (HP_PREFIX + mode, quantity): f"{source}_{mode}_{quantity}"
            for mode in MODES
            for quantity in QUANTITIES
        }

    def _heat_pump_modes(self) -> tuple[str, ...]:
        """The modes of the heat pump's own counters, while the plant shows a
        burner share: the gateway's collections then count the boiler, and the
        heat pump's counters are the basis of the factors (see
        ``burner_share``). Without a burner share there are none."""
        if any(burner_share(self.coordinator, COLLECTIONS[mode]) for mode in MODES):
            return HP_MODES
        return ()

    def _outlier(self, mode: str, reading: CounterReading) -> bool:
        """A single reading far below the last one of the mode, held until a
        later reading confirms it (like the shown counters)."""
        live = self._live.get(mode)
        dropped = live is not None and (
            large_drop(reading.heat, live.heat)
            or large_drop(reading.electricity, live.electricity)
        )
        return self._drops.held(mode, dropped, reading.observed_at)

    def live_origin(self, mode: str) -> str | None:
        """Where the mode's current counter reading came from."""
        live = self._live.get(mode)
        return live.origin if live is not None and live.origin != "restored" else None

    def _roll(self, today: date, now: datetime) -> bool:
        """Start a new day; True when the counters' statistic at midnight is
        to be looked up for the modes the last readings do not start."""
        self._baseline_day = today
        yesterday = today - timedelta(days=1)

        def recent(when: datetime | None) -> bool:
            return (
                when is not None
                and self.today(when) == yesterday
                and now - when <= ROLL_GAP
            )

        # X98: the last readings before midnight start the new day, per mode:
        # a mode not read for longer (its collection paused) keeps no old
        # reading as its start, which would put the evening into the new day.
        baseline = {
            mode: (item.heat, item.electricity)
            for mode, item in self._live.items()
            if recent(self._live_at.get(mode))
        }
        boiler = {
            item: value
            for item, value in self._boiler_live.items()
            if recent(self._boiler_live_at.get(item))
        }
        self._baseline, self._boiler_baseline = baseline, boiler
        if baseline or boiler:
            self._baseline_method = MIDNIGHT
            # Only a mode still read yesterday (paused in the evening) waits
            # for the statistic; one not read for longer (gone) does not.
            if not any(
                mode not in baseline and self._read_on(when, yesterday)
                for mode, when in self._live_at.items()
            ) and not any(
                item not in boiler and self._read_on(when, yesterday)
                for item, when in self._boiler_live_at.items()
            ):
                return False
        else:
            self._baseline_method = None
        return True

    def _read_on(self, when: datetime | None, day: date | None) -> bool:
        return when is not None and day is not None and self.today(when) == day

    def _baseline_missing(self) -> bool:
        """X98: a day started at midnight lacks the start of a mode (or a
        boiler quantity) read today. A mode no longer read (a collection
        that went away, a heat pump's modes without a burner share) never
        asks for the statistic again."""
        if self._baseline_method not in (MIDNIGHT, MIDNIGHT_AND_STATISTICS):
            return False
        day = self._baseline_day
        return any(
            mode not in self._baseline and self._read_on(when, day)
            for mode, when in self._live_at.items()
        ) or any(
            item not in self._boiler_baseline and self._read_on(when, day)
            for item, when in self._boiler_live_at.items()
        )

    def _today_recorded(self, mode: str) -> tuple[Amount, Amount] | None:
        """Today's recorded heat and electricity of a heat pump's mode
        (``hp:...``), only where its counters give no today."""
        if not is_heat_pump_mode(mode):
            return None
        heat = self._recorded_today.get((mode, HEAT))
        power = self._recorded_today.get((mode, ELECTRICITY))
        return (heat, power) if heat is not None and power is not None else None

    def _today(self, mode: str, today: date) -> tuple[float, float] | None:
        base = self._baseline.get(mode)
        live = self._live.get(mode)
        if self._baseline_day != today or base is None or live is None:
            return None
        return live.heat - base[0], live.electricity - base[1]

    async def _async_statistics_baseline(self, today: date) -> None:
        """The counters' long-term statistic in the hour before midnight."""
        if not self._recorder_ready():
            self._lookup = "recorder_unavailable"
            return
        midnight = local_midnight(today, self._zone()).astimezone(UTC)
        ids = self._counter_ids()
        if not ids:
            self._lookup = "no_counters"
            return
        from homeassistant.components.recorder import get_instance
        from homeassistant.components.recorder.statistics import (
            statistics_during_period,
        )

        try:
            rows = await get_instance(self.hass).async_add_executor_job(
                statistics_during_period,
                self.hass,
                midnight - timedelta(hours=1),
                midnight,
                set(ids.values()),
                "hour",
                _ENERGY_UNITS,
                {"state"},
            )
        except Exception as err:  # the value stays unknown
            log_failure(
                _LOGGER,
                logging.DEBUG,
                "A counter statistic could not be read",
                error=err,
            )
            self._lookup = "failed"
            return
        if self._baseline_day != today or (
            self._baseline_method is not None and not self._baseline_missing()
        ):
            self._lookup = "not_needed"
            return
        found: dict[str, tuple[float, float]] = {}
        for mode in (*MODES, *HP_MODES):
            values = []
            for quantity in QUANTITIES:
                entity_id = ids.get((mode, quantity))
                items = rows.get(entity_id, []) if entity_id else []
                state = items[-1].get("state") if items else None
                if not isinstance(state, int | float):
                    break
                values.append(float(state))
            else:
                found[mode] = (values[0], values[1])
        boiler: dict[tuple[str, str], float] = {}
        for item in BOILER_ITEMS if self.boiler else ():
            entity_id = ids.get(item)
            items = rows.get(entity_id, []) if entity_id else []
            state = items[-1].get("state") if items else None
            if isinstance(state, int | float):
                boiler[item] = float(state)
        if self._baseline_method is not None:
            # X98: only the modes the midnight readings did not start.
            found = {
                mode: pair for mode, pair in found.items() if mode not in self._baseline
            }
            boiler = {
                item: value
                for item, value in boiler.items()
                if item not in self._boiler_baseline
            }
        self._lookup = "found" if found or boiler else "no_statistic"
        if not found and not boiler:
            return
        if self._baseline_method is None:
            self._baseline = found
            self._boiler_baseline = boiler
            self._baseline_method = STATISTICS
        else:
            self._baseline = {**self._baseline, **found}
            self._boiler_baseline = {**self._boiler_baseline, **boiler}
            self._baseline_method = MIDNIGHT_AND_STATISTICS
        self._save()
        self._notify()

    # ------------------------------------------------------------ history
    def _recorder_ready(self) -> bool:
        return "recorder" in self.hass.config.components

    def _counter_ids(self) -> dict[tuple[str, str], str]:
        registry = er.async_get(self.hass)
        found: dict[tuple[str, str], str] = {}
        for mode in MODES:
            for quantity in QUANTITIES:
                part = "outputProduced" if quantity == HEAT else "total_electricity"
                suffixes = (
                    _LEGACY[(mode, quantity)],
                    f"heatSources:emon:{_COUNTER_PATH[mode]}:{part}",
                )
                for suffix in suffixes:
                    entity_id = registry.async_get_entity_id(
                        "sensor", DOMAIN, f"{self.gateway_id}:{suffix}"
                    )
                    if entity_id is not None:
                        found[(mode, quantity)] = entity_id
                        break
        if self._heat_pump_modes() and (
            root := heat_pump_root(self.coordinator, current=False)
        ):
            stem = root.strip("/").replace("/", ":")
            resources = getattr(self.coordinator, "resources", None) or {}
            for mode in MODES:
                resource = resources.get(heat_pump_path(root, mode))
                for quantity in QUANTITIES:
                    part = "outputProduced" if quantity == HEAT else "total_electricity"
                    parts: tuple[str, ...] = (part,)
                    if (
                        quantity == ELECTRICITY
                        and resource is not None
                        and compressor_is_electricity(resource)
                    ):
                        # No heater part (#138): the compressor's entity is
                        # the heat pump's electricity.
                        parts = (part, "compressor")
                    for name in parts:
                        entity_id = registry.async_get_entity_id(
                            "sensor",
                            DOMAIN,
                            f"{self.gateway_id}:{stem}:emon:{_COUNTER_PATH[mode]}:{name}",
                        )
                        if entity_id is not None:
                            found[(HP_PREFIX + mode, quantity)] = entity_id
                            break
        if self.boiler:
            found.update(self._boiler_counter_ids(registry))
        self.counter_entities = found
        return found

    def _boiler_counter_ids(
        self, registry: er.EntityRegistry
    ) -> dict[tuple[str, str], str]:
        """The counter entities of a boiler's quantities (P14.4): the
        collection's parts, the heat and the electricity also under their
        older IDs."""
        found: dict[tuple[str, str], str] = {}
        for mode, quantity in BOILER_ITEMS:
            stem = f"heatSources:emon:{_COUNTER_PATH[mode]}"
            part = BOILER_PARTS[quantity]
            suffixes: tuple[str, ...] = (f"{stem}:{part}",)
            if quantity == BOILER_HEAT:
                suffixes = (_LEGACY[(mode, HEAT)], *suffixes)
            elif quantity == AUXILIARY:
                # The boiler's own electricity is the collection's total
                # electricity there (``counter_selection``).
                suffixes = (
                    _LEGACY[(mode, ELECTRICITY)],
                    f"{stem}:total_electricity",
                    *suffixes,
                )
            for suffix in suffixes:
                entity_id = registry.async_get_entity_id(
                    "sensor", DOMAIN, f"{self.gateway_id}:{suffix}"
                )
                if entity_id is not None:
                    found[(mode, quantity)] = entity_id
                    break
        return found

    def _attach_recordings(self) -> None:
        if self._view is not None:
            return
        from .recordings import recordings_view

        view = recordings_view(self.hass, self.gateway_id)
        if view is None:
            return
        self._view = view
        self._unsubscribe.append(view.acquire())
        self._unsubscribe.append(view.add_listener(self._recordings_updated))
        self._acquire_boiler()

    @callback
    def _recordings_updated(self) -> None:
        if self.stopped:
            return
        self._load_recordings(self.today())
        self._notify()

    def _load_recordings(self, today: date) -> None:
        view = self._view
        if view is None or not view.loaded:
            return
        start = history_start(today)
        yesterday = today - timedelta(days=1)
        keys = set(view.measure_keys())
        recorded: dict[tuple[str, str], dict[date, Amount]] = {}
        months: dict[tuple[str, str], dict[date, Amount]] = {}
        current: dict[tuple[str, str], Amount] = {}
        incomplete: dict[tuple[str, str], int] = {}
        incomplete_days: dict[tuple[str, str], set[date]] = {}
        pump = self._heat_pump_recording_keys()
        wanted = {
            **RECORDING_KEYS,
            **pump,
            **(BOILER_RECORDING_KEYS if self.boiler else {}),
        }
        for item, key in wanted.items():
            if key not in keys:
                continue
            if item in pump:
                # Today's hours so far (read locally every hour): today of a
                # heat pump without counters of its own (``value``).
                for value in view.daily(key, today, today):
                    amount = value.value
                    if amount is not None and amount >= 0 and value.c > 0:
                        current[item] = Amount(amount, _recording_source(value.source))
            days: dict[date, Amount] = {}
            for value in view.daily(key, start, yesterday):
                amount = value.value
                # Only confirmed days: a day still open (yesterday before its
                # second read) falls back to the counters. P77: a day the
                # plant recorded only partly (off or not reachable for some
                # hours) is no day of the recordings either.
                if amount is not None and amount >= 0 and value.final:
                    if not value.complete:
                        incomplete[item] = incomplete.get(item, 0) + 1
                        incomplete_days.setdefault(item, set()).add(value.day)
                        continue
                    days[value.day] = Amount(amount, _recording_source(value.source))
            recorded[item] = days
            found: dict[date, Amount] = {}
            month = month_start(start)
            while month < month_start(today):
                result = view.monthly(key, month, today)
                if (
                    result is not None
                    and result.final
                    and result.resolution == "monthly"
                    and not result.gap  # a month without data is no 0 kWh
                    and result.y >= 0
                ):
                    only = (
                        next(iter(result.sources)) if len(result.sources) == 1 else ""
                    )
                    found[month] = Amount(result.y, _recording_source(only))
                month = add_months(month, 1)
            months[item] = found
        self._recorded, self._recorded_months = recorded, months
        self._recorded_today = current
        self._incomplete = incomplete
        self._incomplete_days = incomplete_days
        self._first.clear()

    async def async_refresh(self, *, full: bool = False) -> None:
        """Read the recordings and the counters' daily statistics again."""
        if self.stopped:
            return
        now = dt_util.utcnow()
        today = self.today(now)
        self._attach_recordings()
        self._load_recordings(today)
        report: dict[str, Any] = {"full": full or not self._full_done}
        if self._recorder_ready():
            report["statistics"] = await self._async_count(
                today, full=full or not self._full_done
            )
        else:
            report["statistics"] = "recorder_unavailable"
        if self._baseline_day == today and (
            self._baseline_method is None or self._baseline_missing()
        ):
            await self._async_statistics_baseline(today)
        self.report = report
        self.history_read = True
        self._first.clear()
        self._notify()

    async def _async_count(self, today: date, *, full: bool) -> str:
        ids = self._counter_ids()
        if not ids:
            return "no_counters"
        zone = self._zone()
        start = history_start(today) if full else today - timedelta(days=RECENT_DAYS)
        from homeassistant.components.recorder import get_instance
        from homeassistant.components.recorder.statistics import (
            statistics_during_period,
        )

        try:
            rows = await get_instance(self.hass).async_add_executor_job(
                statistics_during_period,
                self.hass,
                local_midnight(start, zone).astimezone(UTC),
                local_midnight(today, zone).astimezone(UTC),
                set(ids.values()),
                "day",
                _ENERGY_UNITS,
                {"change"},
            )
        except Exception as err:  # keep what is known
            log_failure(
                _LOGGER,
                logging.DEBUG,
                "The counters' statistics could not be read",
                error=err,
            )
            return "failed"
        for item, entity_id in ids.items():
            days: dict[date, float] = {}
            for row in rows.get(entity_id, []):
                change = row.get("change")
                begin = row.get("start")
                if not isinstance(change, int | float) or not isinstance(
                    begin, int | float
                ):
                    continue
                days[datetime.fromtimestamp(begin, zone).date()] = float(change)
            if full and days and min(days) > start:
                # The counter's first day of statistics is incomplete.
                self._partial_first[item] = min(days)
            if (partial := self._partial_first.get(item)) is not None:
                days.pop(partial, None)
            known = self._counted.get(item, {})
            if full:
                known = {}
            else:
                known = {day: value for day, value in known.items() if day < start}
            known.update(days)
            self._counted[item] = known
            if known:
                self._counted_span[item] = (min(known), max(known))
            else:
                self._counted_span.pop(item, None)
        if full:
            self._full_done = True
        return "ok"

    # ------------------------------------------------------------- periods
    def _amount(self, mode: str, quantity: str, day: date) -> Amount | None:
        """A boiler's quantity of a day (P14.4): the recordings first."""
        recorded = self._recorded.get((mode, quantity), {}).get(day)
        return recorded or self._counted_amount((mode, quantity), day)

    def _counted_amount(self, item: tuple[str, str], day: date) -> Amount | None:
        """A day's change of the counters, unless a neighbouring day has no
        statistics (Home Assistant was off) and the recordings fill it: the
        change after such a day carries its energy and the day before is
        partial, so next to a filled day only the recordings count."""
        days = self._counted.get(item, {})
        value = days.get(day)
        if value is None:
            return None
        recorded = self._recorded.get(item, {})
        span = self._counted_span.get(item)
        if span is None:
            span = self._counted_span[item] = (min(days), max(days))
        first, last = span
        for neighbour in (day - timedelta(days=1), day + timedelta(days=1)):
            if (
                first < neighbour < last
                and neighbour not in days
                and neighbour in recorded
            ):
                return None
        return Amount(value, COUNTERS)

    def _pair(self, mode: str, day: date) -> tuple[Amount, Amount] | None:
        """P77: a day's heat and electricity from the same source: the
        counters where they have both (a heat pump of a hybrid system: its
        recordings first), else the other source where it has both. Only
        where neither has both, each comes from where it is, as before."""
        counted = (
            self._counted_amount((mode, HEAT), day),
            self._counted_amount((mode, ELECTRICITY), day),
        )
        recorded = (
            self._recorded.get((mode, HEAT), {}).get(day),
            self._recorded.get((mode, ELECTRICITY), {}).get(day),
        )
        order = (recorded, counted) if is_heat_pump_mode(mode) else (counted, recorded)
        for heat, power in order:
            if heat is not None and power is not None:
                return heat, power
        heat = counted[0] or recorded[0]
        power = counted[1] or recorded[1]
        return (heat, power) if heat is not None and power is not None else None

    def _partly_recorded(self, mode: str, first: date, after: date) -> bool:
        """P87: the plant recorded a day of the month only partly (off or
        not reachable for some hours); its month value then lacks those
        hours, which the counters of that day have."""
        return any(
            first <= day < after
            for quantity in QUANTITIES
            for day in self._incomplete_days.get((mode, quantity), ())
        )

    def _month_pair(self, mode: str, first: date) -> tuple[Amount, Amount] | None:
        heat = self._recorded_months.get((mode, HEAT), {}).get(first)
        power = self._recorded_months.get((mode, ELECTRICITY), {}).get(first)
        return (heat, power) if heat is not None and power is not None else None

    def first_day(self, mode: str) -> date | None:
        """The first day with heat and electricity (or the first month)."""
        if mode in self._first:
            return self._first[mode]
        candidates: set[date] = set()
        for quantity in QUANTITIES:
            candidates.update(self._recorded.get((mode, quantity), {}))
            candidates.update(self._counted.get((mode, quantity), {}))
        days = [day for day in sorted(candidates) if self._pair(mode, day)]
        months = [
            month
            for month in self._recorded_months.get((mode, HEAT), {})
            if self._month_pair(mode, month) is not None
        ]
        found = min((*days[:1], *months), default=None)
        self._first[mode] = found
        return found

    def value(
        self, period: Period, mode: str, now: datetime | None = None
    ) -> PeriodResult | None:
        """Heat and electricity of a period, ``None`` without any day."""
        if period is Period.SINCE_COMMISSIONING:
            live = self._live.get(mode)
            if live is None or live.origin == "restored":
                return None
            return PeriodResult(
                None,
                None,
                live.heat,
                live.electricity,
                frozenset({COUNTERS}),
                frozenset({COUNTERS}),
                0,
                0,
            )
        if period is not Period.TODAY and not self.history_read:
            # Month and year hold only today's counters until the history is
            # read: unknown rather than the value of today.
            return None
        today = self.today(now)
        start, end = bounds(period, today)
        heat = power = 0.0
        heat_sources: set[str] = set()
        power_sources: set[str] = set()
        days = missing = unnetted = 0
        first = self.first_day(mode)
        last = min(end, today) - timedelta(days=1)
        if first is not None:
            month = month_start(max(start, first))
            while month <= last:
                after = add_months(month, 1)
                begin = max(month, start, first)
                finish = min(after - timedelta(days=1), last)
                span = [
                    begin + timedelta(days=offset)
                    for offset in range((finish - begin).days + 1)
                ]
                pairs = [pair for day in span if (pair := self._pair(mode, day))]
                finished = after <= today and month >= start
                # P87: the plant's days leave a defrost out (its hot water is
                # too high), its month value nets it: a finished month with a
                # day whose heat is not from the counters takes the month
                # value once it is confirmed, like the recordings' periods;
                # not where the plant recorded a day only partly and the
                # counters have it (the month value lacks those hours).
                from_recordings = sum(1 for pair in pairs if pair[0].source != COUNTERS)
                monthly = (
                    self._month_pair(mode, month)
                    if finished
                    and (
                        len(pairs) < len(span)
                        or (
                            from_recordings
                            and not self._partly_recorded(mode, month, after)
                        )
                    )
                    else None
                )
                if monthly is not None:
                    pairs = [monthly]
                    days += (after - month).days
                else:
                    days += len(pairs)
                    missing += len(span) - len(pairs)
                    if finished:
                        unnetted += from_recordings
                for heat_amount, power_amount in pairs:
                    heat += heat_amount.kwh
                    power += power_amount.kwh
                    heat_sources.add(heat_amount.source)
                    power_sources.add(power_amount.source)
                month = after
        if end > today:
            current = self._today(mode, today)
            recorded = self._today_recorded(mode)
            if current is not None:
                heat += current[0]
                power += current[1]
                heat_sources.add(COUNTERS)
                power_sources.add(COUNTERS)
                days += 1
            elif recorded is not None:
                # No counters (a hybrid system's heat pump without its own):
                # today's recorded hours so far.
                heat += recorded[0].kwh
                power += recorded[1].kwh
                heat_sources.add(recorded[0].source)
                power_sources.add(recorded[1].source)
                days += 1
            else:
                missing += 1
        if days == 0:
            return None
        return PeriodResult(
            start,
            end,
            heat,
            power,
            frozenset(heat_sources),
            frozenset(power_sources),
            days,
            missing,
            first if first is not None and first > start else None,
            unnetted,
        )

    # ------------------------------------------------------ boiler (P14.4)
    def _boiler_quantities(self, mode: str) -> tuple[str, ...]:
        return tuple(
            quantity for item_mode, quantity in BOILER_ITEMS if item_mode == mode
        )

    def _boiler_day(self, mode: str, day: date) -> dict[str, Amount] | None:
        """A boiler's quantities of a day; none without its heat and fuel."""
        found = {
            quantity: amount
            for quantity in self._boiler_quantities(mode)
            if (amount := self._amount(mode, quantity, day)) is not None
        }
        return found if BOILER_HEAT in found and FUEL in found else None

    def _boiler_month(self, mode: str, first: date) -> dict[str, Amount] | None:
        found = {
            quantity: amount
            for quantity in self._boiler_quantities(mode)
            if (amount := self._recorded_months.get((mode, quantity), {}).get(first))
            is not None
        }
        return found if BOILER_HEAT in found and FUEL in found else None

    def _boiler_today(self, mode: str, today: date) -> dict[str, Amount] | None:
        """Today's quantities from the counters: now less the start of the
        day; none without the heat and the fuel."""
        if self._baseline_day != today:
            return None
        found: dict[str, Amount] = {}
        for quantity in self._boiler_quantities(mode):
            base = self._boiler_baseline.get((mode, quantity))
            live = self._boiler_live.get((mode, quantity))
            if base is not None and live is not None:
                found[quantity] = Amount(live - base, COUNTERS)
        return found if BOILER_HEAT in found and FUEL in found else None

    def boiler_first_day(self, mode: str) -> date | None:
        """The first day (or month) with a boiler's heat and fuel."""
        key = f"boiler:{mode}"
        if key in self._first:
            return self._first[key]
        candidates: set[date] = set()
        for quantity in (BOILER_HEAT, FUEL):
            candidates.update(self._recorded.get((mode, quantity), {}))
            candidates.update(self._counted.get((mode, quantity), {}))
        days = [day for day in sorted(candidates) if self._boiler_day(mode, day)]
        months = [
            month
            for month in self._recorded_months.get((mode, BOILER_HEAT), {})
            if self._boiler_month(mode, month) is not None
        ]
        found = min((*days[:1], *months), default=None)
        self._first[key] = found
        return found

    def boiler_value(
        self, period: Period, mode: str, now: datetime | None = None
    ) -> BoilerPeriodResult | None:
        """A boiler's heat, fuel, auxiliary electricity and solar heat of a
        period (P14.4), like ``value``: ``None`` without any day, and for
        a month or a year until the history was read. Since commissioning is
        the counters' current reading (``boiler_efficiency``)."""
        if period is Period.SINCE_COMMISSIONING or not self.boiler:
            return None
        if period is not Period.TODAY and not self.history_read:
            return None
        today = self.today(now)
        start, end = bounds(period, today)
        amounts: dict[str, float] = {}
        sources: dict[str, set[str]] = {}

        def add(found: dict[str, Amount]) -> None:
            for quantity, amount in found.items():
                amounts[quantity] = amounts.get(quantity, 0.0) + amount.kwh
                sources.setdefault(quantity, set()).add(amount.source)

        days = missing = 0
        first = self.boiler_first_day(mode)
        last = min(end, today) - timedelta(days=1)
        if first is not None:
            month = month_start(max(start, first))
            while month <= last:
                after = add_months(month, 1)
                begin = max(month, start, first)
                finish = min(after - timedelta(days=1), last)
                span = [
                    begin + timedelta(days=offset)
                    for offset in range((finish - begin).days + 1)
                ]
                found = [item for day in span if (item := self._boiler_day(mode, day))]
                monthly = (
                    self._boiler_month(mode, month)
                    if len(found) < len(span) and after <= today and month >= start
                    else None
                )
                if monthly is not None:
                    found = [monthly]
                    days += (after - month).days
                else:
                    days += len(found)
                    missing += len(span) - len(found)
                for item in found:
                    add(item)
                month = after
        if end > today:
            current = self._boiler_today(mode, today)
            if current is not None:
                add(current)
                days += 1
            else:
                missing += 1
        if days == 0:
            return None
        return BoilerPeriodResult(
            start,
            end,
            amounts,
            {quantity: frozenset(found) for quantity, found in sources.items()},
            days,
            missing,
            first if first is not None and first > start else None,
        )

    # ---------------------------------------------------------- diagnostics
    def diagnostics(self) -> dict[str, object]:
        """Counts and states only: no values, dates or identifiers."""
        return {
            "recordings_attached": self._view is not None,
            "counter_entities": len(self.counter_entities),
            "days_recorded": {
                f"{mode}_{quantity}": len(days)
                for (mode, quantity), days in sorted(self._recorded.items())
            },
            "months_recorded": {
                f"{mode}_{quantity}": len(months)
                for (mode, quantity), months in sorted(self._recorded_months.items())
            },
            "days_counted": {
                f"{mode}_{quantity}": len(days)
                for (mode, quantity), days in sorted(self._counted.items())
            },
            # P77: confirmed recorded days left out, recorded only partly.
            "days_recorded_incomplete": {
                f"{mode}_{quantity}": count
                for (mode, quantity), count in sorted(self._incomplete.items())
            },
            "today_start": self._baseline_method
            if self._baseline_day == self.today()
            else None,
            "today_modes": sorted(self._baseline)
            if self._baseline_day == self.today()
            else [],
            "today_start_lookup": self._lookup,
            "history_read": self.history_read,
            "last_refresh": dict(self.report),
        }


def engine_for(
    coordinator: BoschBuderusDataUpdateCoordinator,
) -> PerformanceHistory | None:
    """The history of a coordinator's gateway, started on first use."""
    entry = coordinator.config_entry
    if entry is None:
        return None
    hass = coordinator.hass
    engines = hass.data.setdefault(_ENGINES, {})
    key = (entry.entry_id, coordinator.gateway.gateway_id)
    engine = engines.get(key)
    if engine is None or engine.stopped:
        engine = engines[key] = PerformanceHistory(hass, coordinator)
        entry.async_on_unload(engine.stop)
        entry.async_create_background_task(
            hass, engine.async_start(), "bosch_buderus_heating_performance_start"
        )
    return engine


def existing_engine(
    hass: HomeAssistant, entry_id: str, gateway_id: str
) -> PerformanceHistory | None:
    return hass.data.get(_ENGINES, {}).get((entry_id, gateway_id))


def performance_diagnostics(
    coordinator: BoschBuderusDataUpdateCoordinator,
) -> dict[str, object]:
    """The ``performance`` section of a gateway's diagnostics; never fails."""
    try:
        entry = coordinator.config_entry
        engine = (
            existing_engine(
                coordinator.hass, entry.entry_id, coordinator.gateway.gateway_id
            )
            if entry is not None
            else None
        )
        if engine is None:
            return {"waiting": "not_started"}
        return engine.diagnostics()
    except Exception:  # the report must stay available
        return {"error": "unavailable"}


__all__ = [
    "COLLECTIONS",
    "PerformanceHistory",
    "Period",
    "PeriodResult",
    "engine_for",
    "performance_diagnostics",
]
