"""The recordings of one gateway: reads, entities' values and statistics.

One manager per configuration entry and gateway. The series belong to the
gateway, not to the access they came from, so switching between the local
data port and the cloud never imports anything twice.

Reads (``async_run``):

- Local first. After every start of Home Assistant every candidate path is
  read once with ``sampleRate=all`` (hours of about ten days, days and
  months since the recording began); a path the local access reports busy
  is asked again twice within the same run, so every series (and its
  entities) is known after the first run. Afterwards every hour the hours
  of the last two days (``PT1H``), only of the series something needs:
  every series while the import is on, otherwise the series of enabled
  entities and the energy series other features use (performance factors).
  A series not read for longer than ``LOCAL_FULL_AFTER`` is read with
  ``all`` again once it is needed. A path that answered 404 is tried again
  once a day, one that answered 403 not before the next start. A path whose
  answers fail (another error, no recording) is tried again once a day too
  (one that answered before only after ``LOCAL_FAILURES`` failures in a
  row), so it neither blocks the others nor makes every run read the whole
  history; an answer without any valid value counts as such a failure
  (state ``invalid``, read again after every start too), one in which
  more than half of the slots are invalid is taken but logged once; one whose
  history does not come within ``READ_SECONDS`` is read by its last two
  days only. After a day without local answers the whole
  history is read again. A run without anything to read locally, with the
  local access answering, never falls back to the cloud.
- The cloud only without a working local access and only for the nine
  energy paths (and, on a hybrid system, the heat pump's own six; locally
  they are read first, from the cloud only where the local access does not
  answer them), the cloud-only series of the plant (``gating``) and the
  further series of the local catalogue the plant shows
  (``gating.extra_cloud_keys``: burner, boiler electricity, cooling, pool,
  solar, ventilation, temperatures; energy before temperatures), throttled
  for the many installations without a local access: yesterday until it
  is final (then at most every ``RecordingAccess.reread``) for the series
  something needs, today only for the current month and year or the import,
  and ``backfill_per_run`` older days, months and years per hourly run (none
  in the start run, none after a rate limit until the next day) until the
  history is complete; at most ``reads_per_run`` reads per run. A path
  whose read fails is left out for ``fail_pause`` while the others answer;
  a rate limit, a pause or no connection ends the run, a request a request
  gate held back (not sent) as well. The form and the throttle are those of
  the binding (``ReadPlan.recordings``), never chosen by "local or cloud".
- Nothing is read while no entity, no import and no other feature needs the
  recordings.

Runs start ``START_DELAY`` after the setup in the background and then every
hour at minute ``RUN_MINUTE``, so the hour before has ended for at least 15
minutes. An entity added after a run (the first run finds the series and so
the entities) gets its value at once from what is stored, without a read;
a value that needs a second read (yesterday, rule 5) follows from a read of
the needed series ``CONFIRM_DELAY`` after the start run, unless the hourly
run comes first anyway. The import into the long-term statistics runs only
when switched on in the options.
"""

from __future__ import annotations

import asyncio
import inspect
import logging
from collections import deque
from collections.abc import Callable, Iterable
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime, timedelta, tzinfo
from typing import TYPE_CHECKING, Any, Final
from weakref import WeakSet

from homeassistant.config_entries import ConfigEntry, ConfigEntryState
from homeassistant.core import CALLBACK_TYPE, HassJob, HomeAssistant, callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.event import async_call_later, async_track_time_change
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util
from homeassistant.util.hass_dict import HassKey

from ..burner_share import hybrid_plant
from ..const import DOMAIN
from ..discovery_inventory import discovery_inventory
from ..log_helpers import log_failure
from ..read_plan import RecordingForm, RecordingResolution
from ..rrc_energy_statistics import async_gateway_digest
from .anchor import has_recording_anchor
from .gating import (
    SOFTENER_CIRCUIT,
    allowed_keys,
    circuit_keys,
    extra_cloud_keys,
    gap_value_gateway,
    heat_pump_keys,
    heat_pump_source,
    heat_pump_source_basis,
    icom_can_outdoor,
    icom_gateway,
    icom_heat_pump,
    softener_plant,
    wddw2_plant,
)
from .ledger import CLOUD, LOCAL, DailyValue, Ledger
from .measures import (
    CALCULATED,
    ENVIRONMENTAL,
    RECORDING,
    EntitySpec,
    Measure,
    Statistic,
    boiler_heat,
    entity_specs,
    measures,
    statistic_name,
)
from .parse import (
    HOUR,
    MAX_KWH_PER_HOUR,
    Parsed,
    Rate,
    add_months,
    cloud_unit,
    day_hours,
    hourly_energy_limit,
    is_cloud_recording,
    local_midnight,
    month_start,
    parse_cloud,
    parse_local,
)
from .periods import (
    MONTH_CONFIRM_DAYS,
    Period,
    PeriodValue,
    bounds,
    combine,
    period_value,
)
from .series import (
    ALL_SERIES,
    BY_KEY,
    BY_PATH,
    CIRCUIT_SERIES,
    HEAT_SOURCE_SERIES,
    REQUIRES_ICOM,
    REQUIRES_ICOM_CAN,
    SERIES,
    WDDW2_GAS,
    WDDW2_GAS_VOLUME,
    Quantity,
    Series,
    gas_series,
    mean_samples,
    series_unit_factor,
)
from .sources import Outcome, local_query, read_cloud, read_local
from .span import (
    HISTORY_DONE,
    HISTORY_RATE,
    HOUR_RATE,
    coarse_fill,
    daily_run_at,
    offered_series,
    span_days,
    span_recording,
)

if TYPE_CHECKING:
    from ..coordinator import BoschBuderusDataUpdateCoordinator
    from ..read_plan import RecordingAccess

_LOGGER = logging.getLogger(__name__)

OPTION_IMPORT: Final = "recordings_import"
# The repair offered after an entry with imported statistics was removed.
ISSUE_PREFIX: Final = "recordings_statistics_"
STORE_VERSION: Final = 1
START_DELAY: Final = 90.0
RUN_MINUTE: Final = 20
# Failed reads in a row after which a local path that answered before is
# treated as failing (tried again once a day).
LOCAL_FAILURES: Final = 2
# The state of a local path whose answers hold no valid value at all (X140):
# failing like another failed read, but read again once after every start
# too (an update may have fixed the reading).
INVALID: Final = "invalid"
# A local answer of which more than this share of its slots is no valid value
# (X145, like the decimals 0.9.3-beta.8 rejected while it took whole numbers):
# taken as usual, but logged once per start and named in the diagnostics.
MOSTLY_INVALID_SHARE: Final = 0.5
RECHECK_MISSING: Final = timedelta(days=1)
LOCAL_FULL_AFTER: Final = timedelta(hours=36)
# Long-term statistics of a counter are complete this long after a period.
COUNTER_SETTLE: Final = timedelta(minutes=80)
RUNS_KEPT: Final = 12
# A path the local access reports busy is asked again this often per run,
# this long apart.
BUSY_RETRIES: Final = 2
BUSY_RETRY_SECONDS: Final = 15.0
# Entities added close together get their values worked out once.
VALUES_DELAY: Final = 1.0
# After the start run, the series something needs are read once more this
# much later: a past hour counts only after two reads with the same value
# (rule 5), so yesterday is shown then instead of after the hourly run.
CONFIRM_DELAY: Final = 300.0
# P77: a series counts the hours of a day (``c`` up to 24, one per hour) once
# one of its days has at least this many; only such series show whether the
# plant recorded a day completely.
HOUR_COUNTED_MIN: Final = 20
# A unit text shown in the diagnostics.
# The unit text kept for the diagnostics: the unit only, never a value.
UNIT_TEXT_LENGTH: Final = 16
_MANAGERS: HassKey[dict[tuple[str, str], RecordingsManager]] = HassKey(
    f"{DOMAIN}_recordings"
)
_UNIT_CLASS: Final = {
    Quantity.ENERGY: "energy",
    Quantity.DURATION: "duration",
    Quantity.TEMPERATURE: "temperature",
    Quantity.VOLUME: "volume",
    # Gas by volume (m³): the recorder converts it, and the energy dashboard
    # offers it as a gas source.
    Quantity.GAS: "volume",
    Quantity.COUNT: None,
}
_UNITS: Final = {
    Quantity.ENERGY: {"energy": "kWh"},
    Quantity.DURATION: {"duration": "h"},
    Quantity.TEMPERATURE: {"temperature": "°C"},
    Quantity.VOLUME: {"volume": "L"},
    Quantity.GAS: {"volume": "m³"},
    Quantity.COUNT: None,
}


def import_enabled(entry: ConfigEntry[Any]) -> bool:
    return entry.options.get(OPTION_IMPORT) is True


def statistic_id(digest: str, series: Series) -> str:
    """``bosch_buderus_heating:rec_<digest>_<series>``; the digest is the
    keyed digest of the gateway, never its identifier."""
    return f"{DOMAIN}:rec_{digest[:12]}_{series.key}"


def store_key(entry_id: str, digest: str) -> str:
    return f"{DOMAIN}.recordings.{entry_id}.{digest}"


def statistics_issue_id(digest: str) -> str:
    return f"{ISSUE_PREFIX}{digest[:12]}"


@dataclass(frozen=True, slots=True)
class Shown:
    """What a period entity shows."""

    start: date
    end: date
    value: float
    source: str
    resolution: str
    # The first day of the counter's statistics when it lies after the start
    # of the period (a value from the counters then covers less).
    history_start: date | None = None
    # Parts counted as 0 for want of any data in the period.
    parts_missing: tuple[str, ...] = ()
    # The electric heater's share of the electricity in percent (compressor
    # and heater recorded with data in the period), else None.
    heater_share: float | None = None
    # P77, yesterday from the recordings: the hours the plant recorded at
    # all, the hours of the day and the hours of this series with a value
    # (an hour with negative energy, a defrost, has none); else None.
    hours: tuple[int, int, int | None] | None = None
    # P77: days of a month or year the plant recorded only partly.
    incomplete_days: int = 0


def _source_text(sources: frozenset[str]) -> str:
    if sources == {"counters"}:
        return "counters"
    if sources == {LOCAL}:
        return "local_recording"
    if sources == {CLOUD}:
        return "cloud_recording"
    return "local_and_cloud_recording"


class RecordingsManager:
    def __init__(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry[Any],
        gateway_id: str,
        *,
        now: Callable[[], datetime] = dt_util.utcnow,
    ) -> None:
        self.hass, self.entry, self.gateway_id = hass, entry, gateway_id
        self._now = now
        self._coordinators: WeakSet[BoschBuderusDataUpdateCoordinator] = WeakSet()
        self._latest: BoschBuderusDataUpdateCoordinator | None = None
        self.digest = ""
        self._store: Store[dict[str, Any]] | None = None
        self.ledgers: dict[str, Ledger] = {}
        self.local_paths: dict[str, list[Any]] = {}
        self.cloud_paths: dict[str, list[Any]] = {}
        self.published: dict[str, list[Any]] = {}
        # Parts a published value counts as 0 (``recorded``); not stored,
        # worked out again with the next publication.
        self._missing_parts: dict[str, tuple[str, ...]] = {}
        # The electric heater's share of a published electricity
        # (``heater_share``); not stored either.
        self._heater_shares: dict[str, float] = {}
        # P77: the hours of a published yesterday and the partly recorded
        # days of a published month or year; not stored either.
        self._day_hours: dict[str, tuple[int, int, int | None]] = {}
        self._incomplete_days: dict[str, int] = {}
        # P77: series known to count the hours of a day (``HOUR_COUNTED_MIN``).
        self._hour_counted: set[str] = set()
        self.cloud_done: set[str] = set()
        # The form of the cloud recordings the answers in ``cloud_paths`` came
        # in (stored; a store without it holds the app's answers).
        self.cloud_form: str = RecordingForm.INTERVAL.value
        self.last_local_ok: float | None = None
        self.offset_mismatch: bool | None = None
        # Not stored: 403 is not tried again before the next start.
        self._forbidden: set[tuple[str, str]] = set()
        # When each open cloud interval was read last (not stored).
        self._cloud_read_at: dict[str, float] = {}
        # Cloud paths left out after a failed read, until then (not stored).
        self._cloud_deferred: dict[str, float] = {}
        # The unit a recording answered in, per path, when it was not taken
        # (``unit``) or read for the diagnostics only (stored).
        self.unit_texts: dict[str, str] = {}
        # Energy paths whose last answer named no unit and was taken as kWh
        # (stored, for the diagnostics).
        self.units_assumed: set[str] = set()
        # Paths whose kind of unit changed (a WDDW2's gas from energy to
        # volume or back): the series was built anew (stored).
        self.unit_changed: set[str] = set()
        # The day of the last cloud rate limit: no back-fill until the next.
        self._cloud_limited: date | None = None
        self._cloud_runs_ok = 0
        # Local paths whose whole history was read since the start, those
        # whose whole history did not come in time, and failures in a row.
        self._full_read: set[str] = set()
        self._slow: set[str] = set()
        self._local_failures: dict[str, int] = {}
        # Local paths in the state ``INVALID`` that answered again without a
        # valid value since the start; until then each run reads them (a run
        # that ended before them or found them busy did not).
        self._invalid_read: set[str] = set()
        # Local paths whose last answer taken held mostly invalid slots, with
        # their share (X145, not stored), and those logged since the start.
        self.mostly_invalid: dict[str, float] = {}
        self._mostly_invalid_logged: set[str] = set()
        self._full_done = False
        self.time_zone_on_the_hour: bool | None = None
        self._detected = False
        # The counter entity a calculated value came from, per measure.
        self.counter_entities: dict[str, str] = {}
        self._requested: dict[str, int] = {}
        self._consumers = 0
        # Further series a feature asked to be read every hour (``acquire``),
        # with the number of features asking.
        self._consumer_keys: dict[str, int] = {}
        self._listeners: list[Callable[[], None]] = []
        self._counted: dict[tuple[str, Period], PeriodValue] = {}
        # Where the counter statistics begin, per measure and period start
        # (``None``: not later than the period start); found once.
        self._counter_first: dict[tuple[str, date], date | None] = {}
        self.runs: deque[dict[str, Any]] = deque(maxlen=RUNS_KEPT)
        self.loaded = False
        self.running = False
        self.stopped = False
        self.waiting: str | None = "not_started"
        self.next_run: datetime | None = None
        self._unsubs: list[CALLBACK_TYPE] = []
        self._schedule_wanted = False
        # Working out the entities' values without a read (newly added ones).
        self._values_unsub: CALLBACK_TYPE | None = None
        self._values_after_run = False
        self._values_lock = asyncio.Lock()
        # Closed with its entry: the state was saved then, never again.
        self._closed = False
        # Statistics whose import position was compared with the recorder's
        # rows since the start (``_unknown_rows``).
        self._positions_checked: set[str] = set()
        # The span form (Open Web API): the local day and its reads so far
        # (not stored: a restart on the same day may read again, within the
        # budget of the request gate).
        self._span_day: date | None = None
        self._span_reads = 0

    # ------------------------------------------------------------ lifecycle
    @callback
    def attach(self, coordinator: BoschBuderusDataUpdateCoordinator) -> None:
        self._coordinators.add(coordinator)
        self._latest = coordinator
        if self._schedule_wanted and not self._unsubs and not self.stopped:
            self._schedule()

    @callback
    def detach(self, coordinator: BoschBuderusDataUpdateCoordinator) -> None:
        """A source attempt ended; without any, the timers pause (a new
        attempt of the same gateway resumes them, with the same state)."""
        self._coordinators.discard(coordinator)
        if self._latest is coordinator:
            self._latest = None
        if not self._coordinators:
            self._cancel_timers()

    def _statistic_name(self, language: str, series: Series) -> str:
        if self._boiler_heat(series):
            return statistic_name(language, series, boiler=True)
        return statistic_name(language, series)

    def _boiler_heat(self, series: Series) -> bool:
        """X112: the gateway's heat of a hybrid system is the boiler's."""
        if not boiler_heat(measures((series.key,))[0]):
            return False
        coordinator = self.coordinator()
        if coordinator is None:
            return False
        try:
            return hybrid_plant(coordinator)
        except Exception:  # the name never stops an import
            return False

    def coordinator(self) -> BoschBuderusDataUpdateCoordinator | None:
        latest = self._latest
        if latest is not None and latest in self._coordinators:
            return latest
        return next(iter(self._coordinators), None)

    def recording_access(self) -> RecordingAccess | None:
        """The form and the throttle of the cloud recordings: those of the
        binding of the coordinator (``ReadPlan.recordings``); None without
        one."""
        coordinator = self.coordinator()
        return None if coordinator is None else coordinator.read_plan.recordings

    async def async_start(self, *, schedule: bool = True) -> None:
        self.digest = await async_gateway_digest(self.hass, self.gateway_id)
        # The gateway is back: the options delete its statistics again.
        ir.async_delete_issue(self.hass, DOMAIN, statistics_issue_id(self.digest))
        self._store = Store[dict[str, Any]](
            self.hass,
            STORE_VERSION,
            store_key(self.entry.entry_id, self.digest),
            private=True,
            atomic_writes=True,
        )
        try:
            self._load(await self._store.async_load())
        except Exception as err:
            log_failure(
                _LOGGER,
                logging.WARNING,
                "The stored recordings could not be read",
                error=err,
            )
            self._load(None)
        self.loaded = True
        self.waiting = None
        self._notify()  # entities of the series known from the last run
        if any(key not in self.published for key in self._requested):
            self._schedule_values()
        if self.stopped or not schedule:
            return
        self._schedule_wanted = True
        if self._coordinators:
            self._schedule()

    def _run_minute(self) -> int:
        """The minute of the hourly run: the access's (RV-R5), ``RUN_MINUTE``
        without one."""
        access = self.recording_access()
        return RUN_MINUTE if access is None else access.run_minute

    @callback
    def _schedule(self) -> None:
        self._unsubs.append(async_call_later(self.hass, START_DELAY, self._due_start))
        self._unsubs.append(
            async_track_time_change(
                self.hass, self._due_hourly, minute=self._run_minute(), second=0
            )
        )
        self.next_run = self._now() + timedelta(seconds=START_DELAY)

    @callback
    def _cancel_timers(self) -> None:
        for unsub in tuple(self._unsubs):
            unsub()
        self._unsubs.clear()
        if self._values_unsub is not None:
            self._values_unsub()
            self._values_unsub = None
        self.next_run = None

    def _next_hourly(self) -> datetime:
        """The next hourly run (the access's minute, local time)."""
        now = dt_util.as_local(self._now())
        due = now.replace(minute=self._run_minute(), second=0, microsecond=0)
        if due <= now:
            due += timedelta(hours=1)
        return due

    @callback
    def stop(self) -> None:
        self.stopped = True
        self._cancel_timers()
        managers = self.hass.data.get(_MANAGERS)
        if managers is not None:
            managers.pop((self.entry.entry_id, self.gateway_id), None)

    async def async_close(self) -> None:
        """Stop with the entry (unload, reload, removal) and save the state
        now; a run going on ends with the entry's unload, its state is in it.

        Not left to the delayed save: the next manager of a reload reads the
        file at once and would go on from an earlier import position than
        the rows already imported, and a save after the entry was removed
        would write its file again. Before the file was loaded nothing is
        saved (it would replace the file with an empty state).
        """
        self.stop()
        self._closed = True
        if self._store is None or not self.loaded:
            return
        try:
            await self._store.async_save(self._data())
        except Exception as err:
            log_failure(
                _LOGGER,
                logging.WARNING,
                "The recordings could not be saved",
                error=err,
            )

    @callback
    def _due_start(self, _now: datetime) -> None:
        # Afterwards the hourly run is the next one (diagnostics).
        self.next_run = self._next_hourly()
        self._background("start")

    @callback
    def _schedule_confirm(self) -> None:
        """Read the needed series once more soon after the start run."""
        due = self._now() + timedelta(seconds=CONFIRM_DELAY)
        if self._next_hourly() - due < timedelta(seconds=CONFIRM_DELAY):
            return  # the hourly run comes soon enough
        self._unsubs.append(
            async_call_later(self.hass, CONFIRM_DELAY, self._due_confirm)
        )
        self.next_run = due

    @callback
    def _due_confirm(self, _now: datetime) -> None:
        self.next_run = self._next_hourly()
        self._background("confirm")

    @callback
    def _start_after_cycle(
        self, coordinator: BoschBuderusDataUpdateCoordinator
    ) -> None:
        """A start run that found the cloud unavailable (a new source before
        its first cycle: after a cloud change or a new read plan) runs again
        after the first update of that coordinator with the cloud, not only
        with the hourly run up to an hour later (ON-N3)."""

        @callback
        def updated() -> None:
            if self.running or coordinator.cloud_unavailable():
                return
            release()
            self._background("start")

        remove = coordinator.async_add_listener(updated)

        @callback
        def release() -> None:
            if release in self._unsubs:
                self._unsubs.remove(release)
                remove()

        self._unsubs.append(release)

    @callback
    def _due_hourly(self, now: datetime) -> None:
        self.next_run = now + timedelta(hours=1)
        self._background("hourly")

    @callback
    def request_run(self) -> None:
        """Run soon, for example after the import was switched on."""
        if self._unsubs:
            self._unsubs.append(async_call_later(self.hass, 5, self._due_start))

    def _background(self, reason: str) -> None:
        if self.stopped or self.running:
            return
        self.entry.async_create_background_task(
            self.hass, self.async_run(reason), "bosch_buderus_heating_recordings"
        )

    # --------------------------------------------------------------- store
    def _load(self, data: object) -> None:
        data = data if isinstance(data, dict) else {}
        raw_series = data.get("series")
        self.ledgers = {
            key: Ledger(BY_KEY[key], value)
            for key, value in (
                raw_series.items() if isinstance(raw_series, dict) else ()
            )
            if key in BY_KEY
        }
        self.local_paths = _paths(data.get("local"))
        self.cloud_paths = _paths(data.get("cloud"))
        form = data.get("cloud_form")
        self.cloud_form = (
            form if form in tuple(RecordingForm) else RecordingForm.INTERVAL.value
        )
        zone = dt_util.get_default_time_zone()
        now = self._now()
        for ledger in self.ledgers.values():
            ledger.correct_mean_months(now, zone)
        published = data.get("published")
        self.published = {
            key: value
            for key, value in (published.items() if isinstance(published, dict) else ())
            if isinstance(key, str) and isinstance(value, list) and len(value) in (5, 6)
        }
        done = data.get("cloud_done")
        self.cloud_done = (
            {item for item in done if isinstance(item, str)}
            if isinstance(done, list)
            else set()
        )
        last = data.get("last_local_ok")
        self.last_local_ok = float(last) if isinstance(last, int | float) else None
        units = data.get("units")
        self.unit_texts = {
            path: text
            for path, text in (units.items() if isinstance(units, dict) else ())
            if path in BY_PATH and isinstance(text, str) and _unit_text(text) == text
        }
        changed = data.get("unit_changed")
        self.unit_changed = {
            path
            for path in (changed if isinstance(changed, list) else ())
            if path in BY_PATH
        }
        assumed = data.get("units_assumed")
        self.units_assumed = {
            path
            for path in (assumed if isinstance(assumed, list) else ())
            if path in BY_PATH
        }
        self._recheck_units(
            rechecked=data.get("units_rechecked") is True,
            missing_rechecked=data.get("units_missing_rechecked") is True,
        )

    def _recheck_units(
        self,
        *,
        rechecked: bool = True,
        missing_rechecked: bool = True,
        icom: bool = False,
    ) -> None:
        """A recording left out for its unit is asked again when that unit is
        taken now, and once when an earlier version kept no unit text for it
        (``units_rechecked``). An energy recording left out without a unit
        by an earlier version (now taken as kWh) is asked again once
        (``units_missing_rechecked``). ``icom``: the plant is behind an iCom
        gateway (checked again in each run, when the gateway is known)."""
        for known in (self.local_paths, self.cloud_paths):
            for path, item in list(known.items()):
                if item[0] != "unit":
                    continue
                text = self.unit_texts.get(path)
                missing = (
                    text is None
                    and (not missing_rechecked or BY_PATH[path].missing_unit_watt)
                    and series_unit_factor(BY_PATH[path], None, icom=icom) is not None
                )
                if (
                    missing
                    or (text is None and not rechecked)
                    or (
                        text is not None
                        and series_unit_factor(BY_PATH[path], text, icom=icom)
                        is not None
                    )
                ):
                    del known[path]

    def _energy_limit(self, series: Series) -> float:
        """The upper bound of one hour's energy of a series on this plant
        (``parse.hourly_energy_limit``): higher for a series that counts a
        boiler, never below 1.5 times the known nominal output."""
        coordinator = self.coordinator()
        return hourly_energy_limit(
            series,
            rated_kw=_rated_kw(coordinator),
            boiler_plant=_boiler_plant(coordinator),
        )

    def _data(self) -> dict[str, Any]:
        return {
            "series": {key: ledger.to_dict() for key, ledger in self.ledgers.items()},
            "local": self.local_paths,
            "cloud": self.cloud_paths,
            "cloud_form": self.cloud_form,
            "published": self.published,
            "cloud_done": sorted(self.cloud_done),
            "last_local_ok": self.last_local_ok,
            "units": dict(sorted(self.unit_texts.items())),
            "units_rechecked": True,
            "units_missing_rechecked": True,
            "units_assumed": sorted(self.units_assumed),
            "unit_changed": sorted(self.unit_changed),
        }

    def _save(self) -> None:
        if self._store is not None and not self._closed:
            self._store.async_delay_save(self._data, 10)

    # ------------------------------------------------------------- demand
    @callback
    def request(self, key: str) -> Callable[[], None]:
        """An enabled entity needs its value; returns its release.

        An entity without a value yet gets it from what is stored, without
        a read and without waiting for the next hourly run.
        """
        self._requested[key] = self._requested.get(key, 0) + 1
        if key not in self.published:
            self._schedule_values()

        @callback
        def release() -> None:
            count = self._requested.get(key, 0) - 1
            if count > 0:
                self._requested[key] = count
            else:
                self._requested.pop(key, None)

        return release

    @callback
    def acquire(self, keys: Iterable[str] = ()) -> Callable[[], None]:
        """Another feature (``RecordingsView``) needs the recordings read;
        ``keys`` are further series it needs every hour (P14.4: the burner,
        the boiler's own electricity and solar for the boiler efficiency)."""
        wanted = tuple(dict.fromkeys(keys))
        self._consumers += 1
        for key in wanted:
            self._consumer_keys[key] = self._consumer_keys.get(key, 0) + 1
        released = False

        @callback
        def release() -> None:
            nonlocal released
            if not released:
                released = True
                self._consumers -= 1
                for key in wanted:
                    left = self._consumer_keys.get(key, 0) - 1
                    if left > 0:
                        self._consumer_keys[key] = left
                    else:
                        self._consumer_keys.pop(key, None)

        return release

    def hourly_series(self) -> frozenset[str]:
        """The series read every hour (V5): every series while the import is
        on; otherwise those of enabled entities (their recorded method) and,
        while another feature reads the recordings, the energy series."""
        if import_enabled(self.entry):
            return frozenset(BY_KEY)
        keys: set[str] = set()
        if self._consumers > 0:
            keys.update(series.key for series in SERIES if series.cloud)
            # A hybrid system's heat pump (only read where ``gating`` allows).
            keys.update(series.key for series in HEAT_SOURCE_SERIES)
            # Further series a feature asked for (only read where they are
            # asked at all: the cloud only where ``gating`` allows).
            keys.update(self._consumer_keys)
        wanted = set(self._requested)
        for spec in self.specs():
            if spec.key in wanted and (spec.primary or spec.method == RECORDING):
                keys.update(spec.measure.parts)
        return frozenset(keys)

    @callback
    def _schedule_values(self) -> None:
        if self._values_unsub is not None or self.stopped or not self.loaded:
            return
        self._values_unsub = async_call_later(
            self.hass,
            VALUES_DELAY,
            HassJob(self._due_values, "recordings values", cancel_on_shutdown=True),
        )

    @callback
    def _due_values(self, _now: datetime) -> None:
        self._values_unsub = None
        if self.stopped:
            return
        if self.running:
            # The run publishes too; anything added after it, afterwards.
            self._values_after_run = True
            return
        self.entry.async_create_background_task(
            self.hass, self.async_refresh_values(), "bosch_buderus_heating_recordings"
        )

    async def async_refresh_values(self) -> None:
        """Work out the requested values from the stored series, no read."""
        if self.stopped or not self.loaded:
            return
        now = self._now()
        zone = dt_util.get_default_time_zone()
        try:
            await self._values(now, zone)
        except Exception as err:
            log_failure(
                _LOGGER,
                logging.WARNING,
                "Working out the recordings' values failed",
                error=err,
            )
        self._save()
        self._notify()

    async def _values(self, now: datetime, zone: tzinfo) -> None:
        async with self._values_lock:
            await self._count(now, zone)
            self._publish_all(now, zone)

    def needed(self) -> bool:
        """Read only for an entity, the import or another feature; and once
        after every start, to find the series (and so the entities)."""
        return bool(
            import_enabled(self.entry)
            or self._requested
            or self._consumers > 0
            or not self._detected
        )

    @callback
    def add_listener(self, listener: Callable[[], None]) -> Callable[[], None]:
        self._listeners.append(listener)

        @callback
        def remove() -> None:
            if listener in self._listeners:
                self._listeners.remove(listener)

        return remove

    def _notify(self) -> None:
        for listener in tuple(self._listeners):
            listener()

    # ---------------------------------------------------------------- series
    def _heat_source_series_known(self) -> bool:
        """Whether a series of the heat source has answered before.

        The plant's readings may be missing right after a start (cloud not
        reachable, no local reading yet); stored answers anchor the run then.
        """
        return any(
            row
            and row[0] == "ok"
            and not path.startswith(SOFTENER_CIRCUIT)
            and not (path in BY_PATH and BY_PATH[path].diagnostic)
            for known in (self.local_paths, self.cloud_paths)
            for path, row in known.items()
        )

    def available(self) -> tuple[str, ...]:
        """Series that answered, by key."""
        keys = []
        for series in ALL_SERIES:
            ledger = self.ledgers.get(series.key)
            if ledger is None:
                continue
            local = self.local_paths.get(series.path)
            cloud = self.cloud_paths.get(series.path)
            # A path failing after it answered keeps what was read; so does
            # one answering 404 after it recorded data (SUM16): it stays a
            # part of its sums, which never become the sum of the others.
            if (
                (local and local[0] in ("ok", "failed", INVALID))
                or (cloud and cloud[0] == "ok")
                or ledger.first_day() is not None
            ):
                keys.append(series.key)
        return tuple(keys)

    def delivering(self, key: str) -> bool:
        """SUM16: whether a series still answers with its recording: its
        local path answers, or the cloud answered since the local path last
        failed (404, a failed read, an answer without value or unit). Not
        known yet counts as answering."""
        path = BY_KEY[key].path
        local = self.local_paths.get(path)
        cloud = self.cloud_paths.get(path)
        if local is not None and local[0] == "ok":
            return True
        if cloud is None or cloud[0] != "ok":
            return local is None and cloud is None
        if local is None:
            return True
        return float(cloud[1]) >= float(local[1])

    def usable(self, key: str, value: PeriodValue | None) -> PeriodValue | None:
        """SUM16: a series that no longer answers keeps the values it recorded
        completely (``final``); a period it no longer covers (one still
        running, a day not final) has no value from it, so a sum with it has
        none either and the counters stand in."""
        if value is None or value.final or self.delivering(key):
            return value
        return None

    def heat_source_answered(self, source: str) -> bool:
        """Whether a series of the heat source `source` has answered."""
        answered = set(self.available())
        return any(
            series.heat_source == source and series.key in answered
            for series in ALL_SERIES
        )

    def measures(self) -> tuple[Measure, ...]:
        return measures(self.available())

    def specs(self) -> tuple[EntitySpec, ...]:
        return entity_specs(self.measures())

    def _ledger(self, series: Series) -> Ledger:
        ledger = self.ledgers.get(series.key)
        if ledger is None:
            ledger = self.ledgers[series.key] = Ledger(series)
        return ledger

    # ------------------------------------------------------------------ run
    async def async_run(self, reason: str = "manual") -> None:
        if self.running or self.stopped or not self.loaded:
            return
        if not self.needed():
            self.waiting = "not_needed"
            return
        coordinator = self.coordinator()
        heat = (
            coordinator is None
            or has_recording_anchor(coordinator)
            or self._heat_source_series_known()
        )
        if (
            not heat
            and not softener_plant(coordinator)
            and not wddw2_plant(coordinator)
            and not icom_can_outdoor(coordinator)
        ):
            # A room controller with a bare heat source (no counters, no
            # starts, no heat pump): nothing the recordings belong to.
            self.waiting = "no_heat_source_anchor"
            return
        self.running = True
        now = self._now()
        zone = dt_util.get_default_time_zone()
        if icom_gateway(coordinator):
            # kW of the energy series is taken behind an iCom gateway only,
            # and each of its energy series holds samples of the mean: a
            # stored month kept as a plain sum is corrected (idempotent).
            self._recheck_units(icom=True)
            for ledger in self.ledgers.values():
                if mean_samples(ledger.series, icom=True):
                    ledger.correct_mean_months(now, zone, mean=True)
        report: dict[str, Any] = {
            "reason": reason,
            "at": now.timestamp(),
            "source": None,
            "local_reads": 0,
            "cloud_reads": 0,
            "outcomes": {},
        }
        try:
            self.waiting = None
            done = False
            # A plant with a softener circuit only (no heat source): only
            # the series without a local path are read, from the cloud.
            for driver in self._local_drivers() if heat else []:
                done = await self._run_local(driver, now, zone, report)
                if done:
                    report["source"] = LOCAL
                    break
            if not done:
                if await self._run_cloud(now, zone, report, reason, exclusive=not heat):
                    report["source"] = CLOUD
            elif self._cloud_candidates(now, exclusive=True):
                # The local access has no path of these series.
                await self._run_cloud(now, zone, report, reason, exclusive=True)
            for ledger in self.ledgers.values():
                ledger.settle(now, zone)
                ledger.prune(now)
        except Exception as err:
            log_failure(
                _LOGGER, logging.WARNING, "Reading the recordings failed", error=err
            )
            report["failed"] = True
        try:
            # The import and the entities' values do not depend on each
            # other: a failed import leaves the values, and the reverse.
            if import_enabled(self.entry):
                await self._import(now, zone, report)
        except Exception as err:
            log_failure(
                _LOGGER, logging.WARNING, "Importing the recordings failed", error=err
            )
            report["import_failed"] = True
        try:
            await self._values(now, zone)
            self._detected = True
        except Exception as err:
            log_failure(
                _LOGGER,
                logging.WARNING,
                "Working out the recordings' values failed",
                error=err,
            )
            report["failed"] = True
        finally:
            self.runs.append(report)
            self.running = False
            self._save()
            self._notify()
            if self._values_after_run:
                self._values_after_run = False
                self._schedule_values()
            if (
                reason == "start"
                and report["source"] == LOCAL
                and self._unsubs
                and not self.stopped
            ):
                # Locally only: the cloud's reads stay spread over hours.
                self._schedule_confirm()
            if (
                reason == "start"
                and report.get("cloud") == "unavailable"
                and coordinator is not None
                and self._unsubs
                and not self.stopped
            ):
                self._start_after_cycle(coordinator)

    def _local_drivers(self) -> list[Any]:
        coordinator = self.coordinator()
        selection = getattr(coordinator, "local_selection", None)
        if selection is None:
            return []
        running = getattr(selection, "running_sources", None)
        if not callable(running):
            return []
        return [
            driver
            for driver in running()
            if callable(getattr(driver, "read_explicit", None))
        ]

    def _count_outcome(
        self, report: dict[str, Any], source: str, outcome: Outcome
    ) -> None:
        name = f"{source}_{outcome.value}"
        report["outcomes"][name] = report["outcomes"].get(name, 0) + 1

    async def _run_local(
        self, driver: Any, now: datetime, zone: tzinfo, report: dict[str, Any]
    ) -> bool:
        """Read locally; True when the local access handled the run (it
        answered, even with nothing to read), so the cloud is not asked."""
        stale = (
            self.last_local_ok is None
            or now.timestamp() - self.last_local_ok > LOCAL_FULL_AFTER.total_seconds()
        )
        if stale:
            self._full_read.clear()  # the whole history again
        today = now.astimezone(zone).date()
        wanted = self.hourly_series()
        local_series = self._local_series()
        todo: list[tuple[Series, bool]] = []
        for series in local_series:
            path = series.path
            if (LOCAL, path) in self._forbidden:
                continue
            known = self.local_paths.get(path)
            state = known[0] if known else None
            if state == "unit":
                continue
            if (
                known is not None
                and state in ("missing", "failed", INVALID)
                and now.timestamp() - float(known[1]) < RECHECK_MISSING.total_seconds()
                # An answer without a valid value: once again after a start.
                and not (state == INVALID and path not in self._invalid_read)
            ):
                continue
            history = path not in self._full_read
            if state == "ok" and not history and series.key not in wanted:
                continue  # V5: hourly only what something needs
            # Not read for a while (not needed until now): its history again.
            outdated = (
                known is not None
                and now.timestamp() - float(known[1]) > LOCAL_FULL_AFTER.total_seconds()
            )
            whole = (
                history or state != "ok" or outdated or self._month_open(series, today)
            ) and path not in self._slow
            todo.append((series, whole))
        succeeded = False
        reachable = True
        busy: list[tuple[Series, bool]] = []
        for attempt in range(BUSY_RETRIES + 1):
            if attempt:
                # N3: asked again within the run, so the first run already
                # knows every series and their entities.
                await asyncio.sleep(BUSY_RETRY_SECONDS)
                if self.stopped:
                    break
            busy = []
            for series, whole in todo:
                answer = await read_local(driver, series, local_query(whole, today))
                report["local_reads"] += 1
                self._count_outcome(report, LOCAL, answer.outcome)
                outcome = answer.outcome
                if outcome is Outcome.BUSY:
                    busy.append((series, whole))
                    continue
                if outcome is Outcome.TIMEOUT:
                    # A slow gateway: this path is read by its last two days
                    # from now on; timing out even then, it is failing.
                    if whole:
                        self._slow.add(series.path)
                    else:
                        self._local_failed(series, now)
                if outcome is Outcome.SERVER_ERROR:
                    # The local access is paused: this path is failing.
                    self._local_failed(series, now)
                if outcome in (
                    Outcome.UNREACHABLE,
                    Outcome.TIMEOUT,
                    Outcome.SERVER_ERROR,
                ):
                    reachable = False
                    break
                result = self._take_local(series, answer, whole, now, zone)
                succeeded = succeeded or result
            if not reachable or not busy:
                break
            todo = busy
        if busy and reachable:
            report["local_busy_left"] = len(busy)
        if succeeded:
            self.last_local_ok = now.timestamp()
        self._full_done = bool(self._full_read) and not self._history_pending(
            local_series
        )
        return succeeded or (reachable and not busy)

    def _month_open(self, series: Series, today: date) -> bool:
        """P77: the plant's value of the month that just ended is not
        confirmed yet (``periods._plant_month``). The hourly reads (``PT1H``)
        bring no month value, so such a series is read with its history
        again in the first days of the month until its month value is final
        (two reads after the end of the month with the same value)."""
        if series.quantity is not Quantity.ENERGY:
            return False
        first = month_start(today)
        if today >= first + timedelta(days=MONTH_CONFIRM_DAYS):
            return False
        ledger = self.ledgers.get(series.key)
        # P88: also a month the plant has not reported yet (its value of the
        # month before is confirmed), see ``Ledger.month_awaited``.
        return ledger is not None and ledger.month_awaited(add_months(first, -1))

    def _local_series(self) -> tuple[Series, ...]:
        """The local paths of a run: the catalogue's, the circuits' shown by
        the plant and, on a hybrid system, the heat pump's own (``gating``)."""
        coordinator = self.coordinator()
        pump = heat_pump_keys(coordinator)
        circuits = circuit_keys(coordinator)
        if not pump and not circuits:
            return SERIES
        return (
            *SERIES,
            *(item for item in CIRCUIT_SERIES if item.key in circuits),
            *(item for item in HEAT_SOURCE_SERIES if item.key in pump),
        )

    def _history_pending(self, local_series: tuple[Series, ...] = SERIES) -> bool:
        """A local path still to be read with its whole history: one that
        answered (or never did) and is neither failing nor slow."""
        for series in local_series:
            path = series.path
            known = self.local_paths.get(path)
            if (
                (LOCAL, path) in self._forbidden
                or path in self._full_read
                or path in self._slow
                or (known is not None and known[0] != "ok")
            ):
                continue
            return True
        return False

    def _take_local(
        self, series: Series, answer: Any, whole: bool, now: datetime, zone: tzinfo
    ) -> bool:
        """Keep one local answer: True for a kept recording, False for an
        answer about the path (404, 403, unit, a failed read)."""
        path = series.path
        if answer.outcome is Outcome.OK:
            read_at = self._now()
            parsed = parse_local(
                answer.data,
                series,
                zone,
                read_at,
                gap_values=gap_value_gateway(self.coordinator()),
            )
            if parsed is None:
                self.local_paths[path] = ["unit", read_at.timestamp()]
                self._note_unit(path, getattr(answer.data, "unit", None))
                return False
            if without_value(parsed):
                # X140: no slot is a valid value. A failed read, not a
                # recording; what was read before stays, the counts show in
                # the diagnostics (a series that never answered gets none).
                if (ledger := self.ledgers.get(series.key)) is not None:
                    ledger.note_issues(parsed)
                self.mostly_invalid.pop(path, None)
                self._local_failed(series, now, INVALID)
                return False
            self._note_assumed(path, parsed)
            self._note_mostly_invalid(series, parsed)
            self._ledger(series).merge(
                parsed,
                LOCAL,
                read_at=read_at,
                zone=zone,
                full_history=whole,
                energy_limit=self._energy_limit(series),
            )
            if parsed.offset is not None:
                self.offset_mismatch = (
                    parsed.offset != read_at.astimezone(zone).utcoffset()
                )
            self.local_paths[path] = ["ok", read_at.timestamp()]
            self._local_failures.pop(path, None)
            if whole:
                self._full_read.add(path)
            return True
        if answer.outcome is Outcome.NOT_FOUND:
            self.local_paths[path] = ["missing", now.timestamp()]
        elif answer.outcome is Outcome.FORBIDDEN:
            self._forbidden.add((LOCAL, path))
        else:
            self._local_failed(series, now)
        return False

    def _local_failed(
        self, series: Series, now: datetime, state: str = "failed"
    ) -> None:
        """A failed read: tried again once a day; a path that answered
        before only after ``LOCAL_FAILURES`` failures in a row. ``state``:
        ``INVALID`` for an answer without a valid value (logged once)."""
        path = series.path
        known = self.local_paths.get(path)
        count = self._local_failures.get(path, 0) + 1
        if known is None or known[0] != "ok" or count >= LOCAL_FAILURES:
            if state == INVALID:
                self._invalid_read.add(path)
                if known is None or known[0] != INVALID:
                    _LOGGER.warning(
                        "The plant's recording %s answers locally without a"
                        " valid value; it is read again once a day and after"
                        " the next start",
                        series.key,
                    )
            self.local_paths[path] = [state, now.timestamp()]
            self._local_failures.pop(path, None)
        else:
            self._local_failures[path] = count

    # --------------------------------------------------------------- cloud
    def running_series(self) -> frozenset[str]:
        """The series whose today is needed: every series while the import
        is on, otherwise those of enabled entities of a running period
        (current month, current year)."""
        if import_enabled(self.entry):
            return frozenset(BY_KEY)
        keys: set[str] = set()
        wanted = set(self._requested)
        for spec in self.specs():
            if (
                spec.key in wanted
                and not spec.period.past
                and (spec.primary or spec.method == RECORDING)
                # The heat pump's own values (P15.10) take the days read
                # anyway: no reads of today for them.
                and spec.measure.heat_source is None
            ):
                keys.update(spec.measure.parts)
        return frozenset(keys)

    def _cloud_candidates(self, now: datetime, exclusive: bool = False) -> list[Series]:
        """The series the cloud is asked for: the energy paths of a heat
        pump (not when ``exclusive``) and the series without a local path
        of a plant that shows what they belong to. A hybrid system's heat
        pump's own series come first (the gateway's count the boiler there),
        and not while the local access answers them."""
        coordinator = self.coordinator()
        allowed = allowed_keys(coordinator)
        # Without a working local access only (not ``exclusive``).
        extra = frozenset() if exclusive else extra_cloud_keys(coordinator)
        pump = heat_pump_keys(coordinator)
        ordered = (
            (
                *HEAT_SOURCE_SERIES,
                *(item for item in ALL_SERIES if not item.heat_source),
            )
            if pump
            else ALL_SERIES
        )
        found = [
            series
            for series in ordered
            if series.variant_of is None
            and (
                (
                    series.key in pump
                    and not (
                        exclusive
                        and (self.local_paths.get(series.path) or [None])[0] == "ok"
                    )
                )
                if series.heat_source is not None
                else (
                    (series.cloud and not exclusive)
                    or series.key in extra
                    or series.key in allowed
                )
            )
            and (CLOUD, series.path) not in self._forbidden
            and (self.cloud_paths.get(series.path) or [None])[0] != "unit"
            # A series for the diagnostics only: until it answered once.
            and not (
                series.diagnostic
                and (self.cloud_paths.get(series.path) or [None])[0] == "ok"
            )
            and self._cloud_deferred.get(series.path, 0.0) <= now.timestamp()
        ]
        # Energy before temperatures: what the budget of a run leaves out
        # follows in the next run.
        found.sort(key=lambda series: series.quantity is Quantity.TEMPERATURE)
        return [self._kept(series) for series in found]

    def _kept(self, series: Series) -> Series:
        """The series a path's values are kept under: the gas of a WDDW2 by
        volume once its answers came in m³ or ft³ (``gas_series``)."""
        if series.key == WDDW2_GAS and WDDW2_GAS_VOLUME in self.ledgers:
            return BY_KEY[WDDW2_GAS_VOLUME]
        return series

    def _gas_answer(self, series: Series, unit: object) -> Series:
        """The gas series of a WDDW2 an answer belongs to. When its kind of
        unit changes (energy and volume), the series is built anew under the
        other key (statistics of their own, nothing mixed) and the change
        shows in the diagnostics (``unit_changed``)."""
        if series.key not in (WDDW2_GAS, WDDW2_GAS_VOLUME):
            return series
        text = unit if isinstance(unit, str) else None
        chosen = gas_series(text)
        if series_unit_factor(chosen, text) is None:
            return series  # an unknown unit: not taken (``unit``)
        if chosen.key != series.key and series.key in self.ledgers:
            del self.ledgers[series.key]
            self.unit_changed.add(series.path)
            # Its history is read again for the new kind.
            prefix = f"{series.path}|"
            self.cloud_done = {
                item for item in self.cloud_done if not item.startswith(prefix)
            }
            for task in [key for key in self._cloud_read_at if key.startswith(prefix)]:
                del self._cloud_read_at[task]
        return chosen

    def _current_tasks(
        self, today: date, now: datetime, exclusive: bool = False
    ) -> list[tuple[Series, str, Rate]]:
        """Yesterday for the series something needs (and once for a path
        that never answered, to find the series), today for the running
        periods."""
        needed = self.hourly_series()
        running = self.running_series()
        # A further series that answered 404 is looked for again once a day
        # (``RECHECK_MISSING``), as it is not read otherwise.
        extra = frozenset() if exclusive else extra_cloud_keys(self.coordinator())
        yesterday = today - timedelta(days=1)
        tasks: list[tuple[Series, str, Rate]] = []
        for series in self._cloud_candidates(now, exclusive):
            if series.diagnostic:
                # Its state and unit only: one day, until it answers.
                tasks.append((series, yesterday.isoformat(), Rate.HOUR))
                continue
            if series.key in running:
                tasks.append((series, today.isoformat(), Rate.HOUR))
            known = self.cloud_paths.get(series.path)
            if (
                series.key in needed
                or known is None
                or (
                    (
                        series.key in extra
                        or series.requires in (REQUIRES_ICOM, REQUIRES_ICOM_CAN)
                    )
                    and known[0] == "missing"
                )
                # Answered before without anything kept (read for the
                # diagnostics only by an earlier version): read again.
                or (known[0] == "ok" and series.key not in self.ledgers)
            ):
                tasks.append((series, yesterday.isoformat(), Rate.HOUR))
        return tasks

    def _later_tasks(
        self,
        today: date,
        now: datetime,
        exclusive: bool = False,
        access: RecordingAccess | None = None,
    ) -> list[tuple[Series, str, Rate]]:
        """The back-fill of the series something needs: months, years,
        older months by the day and, for the import, older days by the
        hour; a past interval whose slots are all final is not read again.
        ``access``: the recordings of the run's binding (else asked here)."""
        needed = self.hourly_series()
        hours = import_enabled(self.entry)
        if access is None:
            access = self.recording_access()
        later: list[tuple[Series, str, Rate]] = []
        first = month_start(today)
        for series in self._cloud_candidates(now, exclusive):
            if series.key not in needed or series.diagnostic:
                continue
            for month in (first, add_months(first, -1)):
                later.append((series, f"{month.year:04d}-{month.month:02d}", Rate.DAY))
            for year in (today.year, today.year - 1):
                later.append((series, f"{year:04d}", Rate.MONTH))
            if hours and access is not None:
                # Older days whose hours the cloud is asked for.
                for back in range(2, access.hour_days + 1):
                    later.append(
                        (series, (today - timedelta(days=back)).isoformat(), Rate.HOUR)
                    )
            ledger = self.ledgers.get(series.key)
            if ledger is not None:
                for key, cell in sorted(ledger.months.items(), reverse=True):
                    if cell[1] > 0 and key[:7] < f"{add_months(first, -1):%Y-%m}":
                        later.append((series, key[:7], Rate.DAY))
        return [
            task for task in later if f"{task[0].path}|{task[1]}" not in self.cloud_done
        ]

    def _cloud_tasks(
        self, today: date, now: datetime | None = None
    ) -> list[tuple[Series, str, Rate]]:
        """Every cloud task of a run: the current ones, then the back-fill."""
        moment = now or self._now()
        return [*self._current_tasks(today, moment), *self._later_tasks(today, moment)]

    def _cloud_complete(
        self, series: Series, interval: str, rate: Rate, today: date, zone: tzinfo
    ) -> bool:
        """Every slot of a past interval is final: it is not read again."""
        ledger = self.ledgers.get(series.key)
        if ledger is None:
            return False
        if rate is Rate.HOUR:
            day = date.fromisoformat(interval)
            if day >= today - timedelta(days=1):
                return False
            cell = ledger.day(day)
            return cell is not None and bool(cell[4])
        if rate is Rate.DAY:
            first = date(int(interval[:4]), int(interval[5:]), 1)
            if add_months(first, 1) > today - timedelta(days=1):
                return False
            # Every day needs a final value (a gap counts): an answer with
            # the wrong number of slots left none, so it is read again.
            day = first
            while day < add_months(first, 1):
                cell = ledger.day(day)
                if cell is None or not cell[4]:
                    return False
                day += timedelta(days=1)
            return True
        year = int(interval)
        if year >= today.year:
            return False
        months = [ledger.month(date(year, month, 1)) for month in range(1, 13)]
        return all(cell is not None and bool(cell[4]) for cell in months)

    def _every_run(self, series: Series, interval: str, today: date) -> bool:
        """Today is read every run, yesterday until its day is final; then
        like an older day at most every ``RecordingAccess.reread``."""
        if interval == today.isoformat():
            return True
        yesterday = today - timedelta(days=1)
        if interval != yesterday.isoformat():
            return False
        ledger = self.ledgers.get(series.key)
        cell = ledger.day(yesterday) if ledger is not None else None
        return cell is None or not cell[4]

    def _backfill_allowed(self, reason: str, today: date) -> bool:
        """Older intervals only in hourly runs, after a cloud run without a
        limit, and not on the day of a rate limit."""
        return (
            reason == "hourly"
            and self._cloud_runs_ok > 0
            and self._cloud_limited != today
        )

    async def _run_cloud(
        self,
        now: datetime,
        zone: tzinfo,
        report: dict[str, Any],
        reason: str = "hourly",
        exclusive: bool = False,
    ) -> bool:
        coordinator = self.coordinator()
        if coordinator is None or coordinator.cloud_unavailable():
            report["cloud"] = "unavailable"
            return False
        if not exclusive and not any(
            path.startswith("/heatSources") for path in coordinator.resources
        ):
            # No heat source at all (a room controller, a water softener).
            report["cloud"] = "no_heat_source"
            return False
        client = coordinator.client
        access = coordinator.read_plan.recordings
        self._answers_of(access)
        if access.form is RecordingForm.SPAN:
            return await self._run_span(
                coordinator, access, now, zone, report, exclusive
            )
        icom = icom_gateway(coordinator)
        today = now.astimezone(zone).date()
        tasks = [(*task, False) for task in self._current_tasks(today, now, exclusive)]
        if self._backfill_allowed(reason, today):
            tasks.extend(
                (*task, True)
                for task in self._later_tasks(today, now, exclusive, access)
            )
        budget = access.reads_per_run
        backfill = access.backfill_per_run
        succeeded = False
        limited = False
        failed: list[str] = []
        for series, interval, rate, older in tasks:
            known = self.cloud_paths.get(series.path)
            if (CLOUD, series.path) in self._forbidden or series.path in failed:
                continue
            task = f"{series.path}|{interval}"
            last = self._cloud_read_at.get(task)
            if (
                not self._every_run(series, interval, today)
                and last is not None
                # An open month, year or older day (and yesterday once final)
                # is read again at most this often.
                and now.timestamp() - last < access.reread.total_seconds()
            ):
                continue
            if (
                known
                and known[0] == "missing"
                and now.timestamp() - float(known[1]) < RECHECK_MISSING.total_seconds()
            ):
                continue
            if older and backfill <= 0:
                report["cloud_backfill_left"] = True
                continue
            if budget <= 0:
                report["cloud_budget_used"] = True
                break
            if report["cloud_reads"] and coordinator.cloud_unavailable():
                # Paused or limited meanwhile (the polling's reads).
                report["cloud"] = "unavailable"
                break
            budget -= 1
            if older:
                backfill -= 1
            answer = await read_cloud(
                client, coordinator.gateway.gateway_id, series, interval
            )
            if answer.outcome is Outcome.DEFERRED:
                # A request gate held it back, not sent: no read is counted and
                # the task stays due; the next run goes on.
                report["cloud"] = "deferred"
                break
            report["cloud_reads"] += 1
            self._cloud_read_at[task] = now.timestamp()
            outcome = answer.outcome
            if outcome is Outcome.OK and not is_cloud_recording(answer.data):
                outcome = Outcome.FAILED  # no recording at all: no unit issue
            self._count_outcome(report, CLOUD, outcome)
            if outcome is Outcome.OK:
                read_at = self._now()
                series = self._gas_answer(series, cloud_unit(answer.data))
                parsed = parse_cloud(
                    answer.data,
                    series,
                    interval,
                    zone,
                    read_at,
                    icom=icom,
                    gap_values=gap_value_gateway(coordinator),
                )
                if parsed is None:
                    self.cloud_paths[series.path] = ["unit", read_at.timestamp()]
                    self._note_unit(series.path, cloud_unit(answer.data))
                    continue
                self._note_assumed(series.path, parsed)
                if series.diagnostic:
                    # Read for its state and unit only: no values are kept.
                    self.cloud_paths[series.path] = ["ok", read_at.timestamp()]
                    self._note_unit(series.path, cloud_unit(answer.data))
                    continue
                self._ledger(series).merge(
                    parsed,
                    CLOUD,
                    read_at=read_at,
                    zone=zone,
                    energy_limit=self._energy_limit(series),
                )
                if mean_samples(series, icom=icom):
                    # The unit it was taken in, for the diagnostics.
                    self._note_unit(series.path, cloud_unit(answer.data))
                self.cloud_paths[series.path] = ["ok", read_at.timestamp()]
                succeeded = True
                if self._cloud_complete(series, interval, rate, today, zone):
                    self.cloud_done.add(task)
            elif outcome is Outcome.NOT_FOUND:
                self.cloud_paths[series.path] = ["missing", now.timestamp()]
            elif outcome is Outcome.FORBIDDEN:
                self._forbidden.add((CLOUD, series.path))
            elif outcome is Outcome.FAILED:
                # This path only; the others go on, a few failures end it.
                failed.append(series.path)
                if len(failed) >= access.failures_per_run:
                    break
            else:
                # A rate limit or no connection: the next run goes on.
                limited = outcome is Outcome.RATE_LIMITED
                if limited:
                    self._cloud_limited = today
                break
        if failed and succeeded:
            # Failing while the others answered: left out for a while. When
            # nothing answered, the cloud itself failed; no path is left out.
            until = now.timestamp() + access.fail_pause.total_seconds()
            for path in failed:
                self._cloud_deferred[path] = until
            report["cloud_paths_left_out"] = len(failed)
        if succeeded and not limited:
            self._cloud_runs_ok += 1
        limit = f"{today.year - 2:04d}"
        self.cloud_done = {
            item for item in self.cloud_done if item.rpartition("|")[2] >= limit
        }
        return succeeded

    def _answers_of(self, access: RecordingAccess) -> None:
        """0f Nr. 27: what a cloud refused of its recordings belongs to that
        cloud. After a cloud change (the app's form to the Open Web API's or
        back) a series the other cloud refused (404, a unit it did not take,
        403, a failed read) is asked in the next run of the new cloud, not
        only after ``RECHECK_MISSING``: an app without recordings held the
        Open Web API's back for a day. What was read stays (the ledgers, the
        paths that answered)."""
        form = access.form.value
        if self.cloud_form == form:
            return
        self.cloud_form = form
        self.cloud_paths = {
            path: row for path, row in self.cloud_paths.items() if row[0] == "ok"
        }
        self._forbidden = {item for item in self._forbidden if item[0] != CLOUD}
        self._cloud_deferred.clear()

    def _span_tasks(
        self, series: Series, today: date, zone: tzinfo, access: RecordingAccess
    ) -> list[tuple[str, tuple[date, date] | None]]:
        """The reads of one series in the span form: its whole history as
        days once (not when a local access read it whole: ``floor``), then
        the hours of the days not final within the last ``hour_days`` up to
        yesterday. The days of the history only fill gaps (``coarse_fill``)."""
        ledger = self.ledgers.get(series.key)
        tasks: list[tuple[str, tuple[date, date] | None]] = []
        if (
            RecordingResolution.DAY in access.resolutions
            and f"{series.path}|{HISTORY_DONE}" not in self.cloud_done
            and (ledger is None or ledger.floor is None)
        ):
            tasks.append((HISTORY_RATE, None))
        if RecordingResolution.HOUR in access.resolutions:
            span = span_days(
                ledger,
                today,
                access.hour_days,
                zone,
                hours=series.key in self.hourly_series(),
            )
            if span is not None:
                tasks.append((HOUR_RATE, span))
        return tasks

    async def _run_span(
        self,
        coordinator: BoschBuderusDataUpdateCoordinator,
        access: RecordingAccess,
        now: datetime,
        zone: tzinfo,
        report: dict[str, Any],
        exclusive: bool,
    ) -> bool:
        """The recordings of the Open Web API (``span`` module): once a day
        after the access's run time, each its own request, at most
        ``reads_per_day`` a day; only series the plant's folders list. With
        a local access the local recordings stay the only source."""
        if self._local_drivers():
            report["cloud"] = "local_source"
            return False
        local_now = now.astimezone(zone)
        today = local_now.date()
        run_at = daily_run_at(today, zone, access)
        if local_now < run_at:
            report["cloud"] = "not_due"
            return False
        offered = offered_series(
            discovery_inventory(self.hass, self.entry.entry_id).resources(
                self.gateway_id
            ),
            (series.path for series in ALL_SERIES),
        )
        if not offered:
            # Not discovered yet: nothing is guessed.
            report["cloud"] = "series_unknown"
            return False
        if self._span_day != today:
            self._span_day, self._span_reads = today, 0
        # At most one read set per series a day, plus a few: bound to the
        # number of series the plant has (OA-P-15).
        per_day = min(access.reads_per_day or access.reads_per_run, len(offered) + 10)
        budget = min(access.reads_per_run, per_day - self._span_reads)
        gateway_id = coordinator.gateway.gateway_id
        succeeded = False
        stop = False
        failed: list[str] = []
        for series in self._cloud_candidates(now, exclusive):
            if stop:
                break
            if series.path not in offered or series.diagnostic:
                continue
            known = self.cloud_paths.get(series.path)
            if known and known[0] == "ok" and float(known[1]) >= run_at.timestamp():
                continue  # read today
            if (
                known
                and known[0] == "missing"
                and now.timestamp() - float(known[1]) < RECHECK_MISSING.total_seconds()
            ):
                continue
            for interval, span in self._span_tasks(series, today, zone, access):
                if budget <= 0:
                    report["cloud_budget_used"] = True
                    stop = True
                    break
                answer = await read_cloud(
                    coordinator.client, gateway_id, series, interval, span=span
                )
                outcome = answer.outcome
                if outcome is Outcome.DEFERRED:
                    # Not sent (plan 3.12): not counted, the next run goes on.
                    report["cloud"] = "deferred"
                    stop = True
                    break
                budget -= 1
                self._span_reads += 1
                report["cloud_reads"] += 1
                recording = (
                    span_recording(answer.data) if outcome is Outcome.OK else None
                )
                if outcome is Outcome.OK and recording is None:
                    outcome = Outcome.FAILED  # no recording at all
                self._count_outcome(report, CLOUD, outcome)
                if recording is not None:
                    read_at = self._now()
                    parsed = parse_local(
                        recording,
                        series,
                        zone,
                        read_at,
                        gap_values=gap_value_gateway(coordinator),
                    )
                    if parsed is None:
                        self.cloud_paths[series.path] = ["unit", read_at.timestamp()]
                        self._note_unit(series.path, recording.unit)
                        break
                    self._note_assumed(series.path, parsed)
                    ledger = self._ledger(series)
                    ledger.merge(
                        coarse_fill(ledger, parsed),
                        CLOUD,
                        read_at=read_at,
                        zone=zone,
                        full_history=span is None,
                        energy_limit=self._energy_limit(series),
                    )
                    self.cloud_paths[series.path] = ["ok", read_at.timestamp()]
                    if span is None:
                        self.cloud_done.add(f"{series.path}|{HISTORY_DONE}")
                    succeeded = True
                    continue
                if outcome is Outcome.NOT_FOUND:
                    self.cloud_paths[series.path] = ["missing", now.timestamp()]
                elif outcome is Outcome.FORBIDDEN:
                    self._forbidden.add((CLOUD, series.path))
                elif outcome is Outcome.FAILED:
                    failed.append(series.path)
                    stop = len(failed) >= access.failures_per_run
                else:
                    # A rate limit or no connection: the next run goes on.
                    if outcome is Outcome.RATE_LIMITED:
                        self._cloud_limited = today
                    stop = True
                break
        if failed:
            # Unlike the app's form, a failed series waits for the next day's
            # run (at most the fail pause) also when nothing answered: the
            # hourly runs never repeat it within the day. A rate limit needs
            # no mark of its own (``_cloud_limited`` is the app's back-fill
            # rule): the request gate holds the access, and the reads of a day
            # (``_span_reads``, not stored) stay bounded by ``per_day``.
            next_run = daily_run_at(today + timedelta(days=1), zone, access)
            until = min(
                next_run.timestamp(),
                now.timestamp() + access.fail_pause.total_seconds(),
            )
            for path in failed:
                self._cloud_deferred[path] = until
            report["cloud_paths_left_out"] = len(failed)
        if succeeded:
            self._cloud_runs_ok += 1
        return succeeded

    def _note_assumed(self, path: str, parsed: Any) -> None:
        """Whether the path's last answer was taken as kWh without a unit."""
        if parsed.issues.get("unit_assumed_kwh"):
            self.units_assumed.add(path)
        else:
            self.units_assumed.discard(path)

    def _note_mostly_invalid(self, series: Series, parsed: Parsed) -> None:
        """Whether the path's last local answer taken held mostly invalid
        slots (X145): the valid ones are taken; a warning once per start."""
        path = series.path
        share = invalid_share(parsed)
        if share <= MOSTLY_INVALID_SHARE:
            self.mostly_invalid.pop(path, None)
            return
        self.mostly_invalid[path] = share
        if path in self._mostly_invalid_logged:
            return
        self._mostly_invalid_logged.add(path)
        _LOGGER.warning(
            "The plant's recording %s answers locally with %d %% of its values"
            " not valid; the valid ones are taken",
            series.key,
            round(share * 100),
        )

    def _note_unit(self, path: str, unit: object) -> None:
        """Keep the unit a recording answered in, as a safe text."""
        text = _unit_text(unit)
        if text is not None:
            self.unit_texts[path] = text

    # -------------------------------------------------------------- import
    def recorder_ready(self) -> bool:
        return "recorder" in self.hass.config.components

    async def _import(
        self, now: datetime, zone: tzinfo, report: dict[str, Any]
    ) -> None:
        if not self.recorder_ready():
            report["import"] = "recorder_unavailable"
            return
        from homeassistant.components.recorder import get_instance
        from homeassistant.components.recorder.models import (
            StatisticData,
            StatisticMeanType,
            StatisticMetaData,
        )
        from homeassistant.components.recorder.statistics import (
            async_add_external_statistics,
        )

        self.time_zone_on_the_hour = on_the_hour(now, zone)
        if not self.time_zone_on_the_hour:
            # The recorder takes rows on the full UTC hour only; local hours
            # of a zone with a half-hour offset never are.
            report["import"] = "time_zone_not_on_the_hour"
            return
        instance = get_instance(self.hass)
        can_clear = clears_ranges(instance)
        language = self.hass.config.language
        written = 0
        failed = 0
        for key in self.available():
            ledger = self.ledgers[key]
            series = ledger.series
            wanted = statistic_id(self.digest, series)
            try:
                earlier: tuple[float, list[int], bool] | None = None
                later: list[int] | None = None
                position = ledger.import_position
                if position is None:
                    start = ledger.import_start(zone)
                    if start is None:
                        continue
                    earlier = await instance.async_add_executor_job(
                        _earlier_import, self.hass, wanted, start
                    )
                elif key not in self._positions_checked:
                    later = await instance.async_add_executor_job(
                        _rows_from, self.hass, wanted, position
                    )
                # No await from here on: switched off or deleted meanwhile,
                # nothing is written (and nothing marked as written).
                if not import_enabled(self.entry):
                    break
                self._positions_checked.add(key)
                if earlier is not None:
                    self._begin_import(ledger, wanted, earlier, zone, can_clear)
                if later is not None:
                    self._unknown_rows(ledger, wanted, later, can_clear)
                plan = ledger.plan(now, zone, can_clear=can_clear, commit=False)
                if any(row[0] % HOUR for row in plan.rows):
                    # A plant clock off the full hour: nothing is written.
                    report["import_rows_not_on_the_hour"] = (
                        report.get("import_rows_not_on_the_hour", 0) + 1
                    )
                    continue
                if plan.clear is not None and can_clear:
                    instance.async_clear_statistics(
                        [wanted],
                        start_time=datetime.fromtimestamp(plan.clear[0], UTC),
                        end_time=datetime.fromtimestamp(plan.clear[1], UTC),
                    )
                if plan.rows:
                    metadata = StatisticMetaData(
                        mean_type=StatisticMeanType.ARITHMETIC
                        if series.mean
                        else StatisticMeanType.NONE,
                        has_sum=not series.mean,
                        name=self._statistic_name(language, series),
                        source=DOMAIN,
                        statistic_id=wanted,
                        unit_class=_UNIT_CLASS[series.quantity],
                        unit_of_measurement=series.unit,
                    )
                    rows = [
                        StatisticData(
                            start=datetime.fromtimestamp(start, UTC),
                            mean=y / c,
                            min=y / c,
                            max=y / c,
                        )
                        if series.mean
                        else StatisticData(
                            start=datetime.fromtimestamp(start, UTC),
                            sum=total,
                            state=total,
                        )
                        for start, y, c, total in plan.rows
                    ]
                    async_add_external_statistics(self.hass, metadata, rows)
                    written += len(rows)
                ledger.commit(plan)
            except Exception as err:  # this series only; tried again next run
                failed += 1
                log_failure(
                    _LOGGER, logging.WARNING, "Importing a recording failed", error=err
                )
        report["imported_rows"] = written
        if failed:
            report["import_failed_series"] = failed

    def _begin_import(
        self,
        ledger: Ledger,
        wanted: str,
        earlier: tuple[float, list[int], bool],
        zone: tzinfo,
        can_clear: bool,
    ) -> None:
        """Start a series' import on top of what an earlier import left (a
        new entry, a lost state): its rows from the first recorded day on
        are cleared or, where the recorder cannot clear a range, written
        again or made neutral; the sum before them continues."""
        from homeassistant.components.recorder import get_instance

        base, existing, before = earlier
        stale: list[int] = []
        if existing:
            instance = get_instance(self.hass)
            if can_clear:
                instance.async_clear_statistics(
                    [wanted],
                    start_time=datetime.fromtimestamp(existing[0], UTC),
                    end_time=datetime.fromtimestamp(existing[-1] + HOUR, UTC),
                )
            elif not before:
                # Every row is written again from the first day: clear all.
                instance.async_clear_statistics([wanted])
            else:
                stale = existing
        ledger.start_import(0.0 if ledger.series.mean else base, zone, stale)

    def _unknown_rows(
        self, ledger: Ledger, wanted: str, later: list[int], can_clear: bool
    ) -> None:
        """Rows of the recorder from the import position on that the import
        does not know: its state was saved before they were written (Home
        Assistant ended without its last save). They are cleared, or where
        the recorder cannot clear a range written over or made neutral; the
        import goes on from its position and the sum never falls."""
        unknown = ledger.unknown_rows(later)
        if not unknown:
            return
        ledger.stats["import_rows_unknown"] += len(unknown)
        if can_clear:
            from homeassistant.components.recorder import get_instance

            get_instance(self.hass).async_clear_statistics(
                [wanted],
                start_time=datetime.fromtimestamp(unknown[0], UTC),
                end_time=datetime.fromtimestamp(unknown[-1] + HOUR, UTC),
            )
        else:
            ledger.keep_stale(unknown)

    async def async_delete_statistics(self) -> int:
        """Remove every imported statistic of this gateway; the import is
        switched off by the caller. Returns how many statistics."""
        from homeassistant.components.recorder import get_instance
        from homeassistant.components.recorder.statistics import (
            async_list_statistic_ids,
        )

        if not self.recorder_ready():
            return 0
        if not self.digest:
            # Asked for before the start finished.
            self.digest = await async_gateway_digest(self.hass, self.gateway_id)
        known = sorted(statistic_id(self.digest, series) for series in ALL_SERIES)
        listed = await async_list_statistic_ids(self.hass)
        found = {item.get("statistic_id") for item in listed} & set(known)
        for ledger in self.ledgers.values():
            ledger.stop_import()
        # All of them: a row a running import has just handed over may not
        # be listed yet; the recorder clears after it.
        get_instance(self.hass).async_clear_statistics(known)
        self._save()
        return len(found)

    # ------------------------------------------------------------- counters
    async def _count(self, now: datetime, zone: tzinfo) -> None:
        """The counters' change (or mean) over the periods entities need."""
        self._counted = {}
        if not self.recorder_ready() or not self._requested:
            return
        from homeassistant.components.recorder import get_instance
        from homeassistant.components.recorder.statistics import (
            statistic_during_period,
        )

        registry = er.async_get(self.hass)
        instance = get_instance(self.hass)
        today = now.astimezone(zone).date()
        for spec in self.specs():
            measure = spec.measure
            counter = measure.counter
            if counter is None or spec.key not in self._requested:
                continue
            if (measure.key, spec.period) in self._counted:
                continue
            entity_id = next(
                (
                    found
                    for suffix in counter.suffixes
                    if (
                        found := registry.async_get_entity_id(
                            "sensor", DOMAIN, f"{self.gateway_id}:{suffix}"
                        )
                    )
                    is not None
                ),
                None,
            )
            if entity_id is None:
                continue
            self.counter_entities[measure.key] = entity_id
            first, after = bounds(spec.period, today)
            start = local_midnight(first, zone).astimezone(UTC)
            end = min(local_midnight(after, zone).astimezone(UTC), now)
            kind = "mean" if counter.statistic is Statistic.MEAN else "change"
            try:
                result = await instance.async_add_executor_job(
                    statistic_during_period,
                    self.hass,
                    start,
                    end,
                    entity_id,
                    {kind},
                    _UNITS[measure.quantity],
                )
            except Exception as err:  # one value only
                log_failure(
                    _LOGGER,
                    logging.DEBUG,
                    "A counter statistic could not be read",
                    error=err,
                )
                continue
            value = result.get(kind)
            if not isinstance(value, int | float):
                continue
            if kind == "change" and spec.period is not Period.YESTERDAY:
                await self._async_counter_start(
                    instance, entity_id, measure, first, after, zone, now
                )
            self._counted[(measure.key, spec.period)] = PeriodValue(
                first,
                after,
                float(value),
                1.0,
                spec.period.past
                and now >= local_midnight(after, zone) + COUNTER_SETTLE,
                "hourly",
                frozenset({"counters"}),
            )

    async def _async_counter_start(
        self,
        instance: Any,
        entity_id: str,
        measure: Measure,
        first: date,
        after: date,
        zone: tzinfo,
        now: datetime,
    ) -> None:
        """The first day of a counter's statistics within a period (read
        once per period); only a later start than the period's is kept."""
        if (measure.key, first) in self._counter_first:
            return
        from homeassistant.components.recorder.statistics import (
            statistics_during_period,
        )

        try:
            rows = await instance.async_add_executor_job(
                statistics_during_period,
                self.hass,
                local_midnight(first, zone).astimezone(UTC),
                min(local_midnight(after, zone).astimezone(UTC), now),
                {entity_id},
                "day",
                _UNITS[measure.quantity],
                {"change"},
            )
        except Exception as err:  # the attribute stays out
            log_failure(
                _LOGGER,
                logging.DEBUG,
                "A counter statistic could not be read",
                error=err,
            )
            return
        days = [
            datetime.fromtimestamp(row["start"], zone).date()
            for row in rows.get(entity_id, [])
            if isinstance(row.get("start"), int | float)
            and isinstance(row.get("change"), int | float)
        ]
        begin = min(days, default=None)
        if begin is None:
            # No row: nothing to say, and no answer kept either.
            return
        self._counter_first[(measure.key, first)] = begin if begin > first else None

    # --------------------------------------------------------------- values
    def recorded(
        self, measure: Measure, period: Period, today: date
    ) -> PeriodValue | None:
        """The recorded value of a measure's period: the sum of its parts.

        Electricity without a counter to fall back on (the energy monitoring
        of an iCom gateway): an electric heater part without any data in the
        whole period counts as 0 when the compressor has data, and the value
        names it (``missing``); a compressor gap stays a gap.
        """
        raw: dict[str, PeriodValue | None] = {}
        for part in measure.parts:
            ledger = self.ledgers.get(part)
            raw[part] = (
                period_value(ledger, period, today, self.day_complete)
                if ledger is not None
                else None
            )
        # SUM16: a part that no longer answers counts only where it recorded
        # the period completely.
        values = {part: self.usable(part, value) for part, value in raw.items()}
        if measure.kind == ENVIRONMENTAL:
            heat, *electricity_parts = measure.parts
            if len(electricity_parts) == 1:
                return _difference(values[heat], values[electricity_parts[0]])
            # X113: the electricity of several parts (compressor and heater of
            # an iCom heat pump) as its own measure counts it.
            electricity = self.recorded(
                replace(
                    measure,
                    kind="electricity",
                    parts=tuple(electricity_parts),
                    primary=RECORDING,
                ),
                period,
                today,
            )
            return _difference(values[heat], electricity)
        heater = next(
            (part for part in measure.parts if BY_KEY[part].kind == "eheater"), None
        )
        # Without any data in the period (not: data it stopped recording).
        found = raw.get(heater) if heater is not None else None
        others = [value for part, value in values.items() if part != heater]
        if (
            heater is not None
            and measure.kind == "electricity"
            and measure.counter is None
            and (found is None or found.gap)
            and self._answered(BY_KEY[heater].path)
            and others
            and all(value is not None and not value.gap for value in others)
        ):
            first = others[0]
            assert first is not None
            values[heater] = PeriodValue(
                first.start,
                first.end,
                0.0,
                0.0,
                first.final,
                first.resolution,
                frozenset(),
                frozenset({BY_KEY[heater].kind}),
            )
        if any(value is None for value in values.values()):
            return None
        return combine([value for value in values.values() if value is not None])

    def _answered(self, path: str) -> bool:
        """The path has answered (or answers 404): its state is known."""
        return any(
            (known := paths.get(path)) is not None and known[0] in ("ok", "missing")
            for paths in (self.local_paths, self.cloud_paths)
        )

    def _candidate(self, spec: EntitySpec, today: date) -> PeriodValue | None:
        recorded = self.recorded(spec.measure, spec.period, today)
        counted = self._counted.get((spec.measure.key, spec.period))
        if not spec.primary:
            chain = [counted] if spec.method == CALCULATED else [recorded]
        elif spec.measure.primary == RECORDING:
            chain = [recorded, counted]
        else:
            chain = [counted, recorded]
        # A recorded gap (rule 7) falls back to the next source; with none,
        # the gap itself (no value).
        found = [item for item in chain if item is not None]
        return next(
            (item for item in found if not item.gap), found[0] if found else None
        )

    def _publish_all(self, now: datetime, zone: tzinfo) -> None:
        today = now.astimezone(zone).date()
        wanted = set(self._requested)
        for spec in self.specs():
            if spec.key not in wanted:
                continue
            candidate = self._candidate(spec, today)
            if candidate is None or (spec.period.past and not candidate.final):
                # A past period changes only once its new value is final;
                # until then the last one shown stays (with its dates).
                if not spec.period.past:
                    self.published.pop(spec.key, None)
                    self._forget(spec.key)
                continue
            value = candidate.value(spec.measure.mean)
            if value is None:
                # A gap: no value rather than the last one or a zero.
                self.published.pop(spec.key, None)
                self._forget(spec.key)
                continue
            item: list[Any] = [
                candidate.start.isoformat(),
                candidate.end.isoformat(),
                round(value, 4),
                _source_text(candidate.sources),
                candidate.resolution,
            ]
            history = (
                self._counter_first.get((spec.measure.key, candidate.start))
                if candidate.sources == {"counters"}
                else None
            )
            if history is not None:
                item.append(history.isoformat())
            self.published[spec.key] = item
            if candidate.missing:
                self._missing_parts[spec.key] = tuple(sorted(candidate.missing))
            else:
                self._missing_parts.pop(spec.key, None)
            share = (
                self._heater_share(spec, today)
                if spec.method == RECORDING
                and "counters" not in candidate.sources
                and not candidate.missing
                else None
            )
            if share is None:
                self._heater_shares.pop(spec.key, None)
            else:
                self._heater_shares[spec.key] = share
            self._note_completeness(spec, candidate)

    def _forget(self, key: str) -> None:
        """What is worked out with a published value, once it is gone."""
        self._missing_parts.pop(key, None)
        self._heater_shares.pop(key, None)
        self._day_hours.pop(key, None)
        self._incomplete_days.pop(key, None)

    def _note_completeness(self, spec: EntitySpec, candidate: PeriodValue) -> None:
        """P77: for a value from the recordings, how completely the plant
        recorded it: yesterday's hours, the partly recorded days of a month
        or a year."""
        self._day_hours.pop(spec.key, None)
        self._incomplete_days.pop(spec.key, None)
        if "counters" in candidate.sources:
            return
        if candidate.incomplete_days:
            self._incomplete_days[spec.key] = candidate.incomplete_days
        if spec.period is not Period.YESTERDAY:
            return
        day = candidate.start
        recorded = self.day_hours_recorded(day)
        if recorded is None:
            return
        own: int | None = None
        measure = spec.measure
        if (
            measure.quantity is Quantity.ENERGY
            and len(measure.parts) == 1
            and measure.kind != ENVIRONMENTAL
            and (ledger := self.ledgers.get(measure.parts[0])) is not None
            and ledger in self._hour_counted_ledgers()
            and (cell := ledger.day(day)) is not None
        ):
            # The hours of this series with a value: fewer than the plant
            # recorded where it left out hours with negative energy.
            own = round(float(cell[1]))
        self._day_hours[spec.key] = (
            recorded,
            day_hours(day, dt_util.get_default_time_zone()),
            own,
        )

    def _heater_share(self, spec: EntitySpec, today: date) -> float | None:
        """The electric heater's share of a recorded electricity in percent:
        heater / (compressor + heater) x 100, one decimal, when both parts
        have data in the period and their sum is above 0; else None (a
        share of 0 would be a guess)."""
        measure = spec.measure
        if measure.kind != "electricity" or len(measure.parts) != 2:
            return None
        kinds = {BY_KEY[part].kind: part for part in measure.parts}
        if set(kinds) != {"compressor", "eheater"}:
            return None
        values: dict[str, float] = {}
        for kind, part in kinds.items():
            ledger = self.ledgers.get(part)
            found = (
                period_value(ledger, spec.period, today) if ledger is not None else None
            )
            if found is None or found.gap:
                return None
            values[kind] = found.y
        total = values["compressor"] + values["eheater"]
        if total <= 0:
            return None
        return round(values["eheater"] / total * 100, 1)

    def shown(self, spec: EntitySpec) -> Shown | None:
        item = self.published.get(spec.key)
        if item is None:
            return None
        try:
            return Shown(
                date.fromisoformat(item[0]),
                date.fromisoformat(item[1]),
                float(item[2]),
                str(item[3]),
                str(item[4]),
                date.fromisoformat(item[5]) if len(item) > 5 else None,
                self._missing_parts.get(spec.key, ()),
                self._heater_shares.get(spec.key),
                self._day_hours.get(spec.key),
                self._incomplete_days.get(spec.key, 0),
            )
        except TypeError, ValueError:
            return None

    # ---------------------------------------------------------- internal API
    def daily(self, key: str, start: date, end: date) -> tuple[DailyValue, ...]:
        """Days of a series or measure (electricity: the sum of its parts,
        only on days every part knows; X127: the environmental energy is heat
        minus electricity).

        X98: a day on which one part has no data (``c <= 0``) is a gap, so
        the counters stand in for it as in ``recorded``; never a day with
        the compressor's electricity alone. Like there, an electric heater
        part without data counts as 0 for electricity without a counter to
        fall back on (the energy monitoring of an iCom gateway).
        """
        measure = next((item for item in self.measures() if item.key == key), None)
        if measure is None:
            return ()
        counted = self._hour_counted_ledgers()
        return tuple(
            item
            if self.day_complete(item.day, counted)
            else replace(item, complete=False)
            for item in self._daily(measure, start, end)
        )

    def _hour_counted_ledgers(self) -> list[Ledger]:
        """P77: the energy series that count the hours of a day, one value
        per hour (``HOUR_COUNTED_MIN``); not a series of mean samples, whose
        days always count every hour, and none behind an iCom gateway."""
        if icom_gateway(self.coordinator()):
            return []
        found: list[Ledger] = []
        for key, ledger in self.ledgers.items():
            series = ledger.series
            if series.quantity is not Quantity.ENERGY or series.minute_sums:
                continue
            if key not in self._hour_counted:
                if not any(
                    float(cell[1]) >= HOUR_COUNTED_MIN for cell in ledger.days.values()
                ):
                    continue
                self._hour_counted.add(key)
            found.append(ledger)
        return found

    def day_hours_recorded(
        self, day: date, counted: list[Ledger] | None = None
    ) -> int | None:
        """P77: how many hours of a day the plant recorded at all: the most
        hours any energy series has a value for. A defrost leaves out an hour
        of one series only (its energy is negative); while the plant is off
        or not reachable every series lacks the hour. None without a series
        that counts hours."""
        found: float | None = None
        for ledger in self._hour_counted_ledgers() if counted is None else counted:
            cell = ledger.day(day)
            if cell is not None and (found is None or float(cell[1]) > found):
                found = float(cell[1])
        return None if found is None else round(found)

    def day_complete(self, day: date, counted: list[Ledger] | None = None) -> bool:
        """P77: whether the plant recorded every hour of a day (at least 24,
        or the 23 of the day summer time begins). Unknown counts as complete,
        as before: a plant whose series do not count hours, a day no energy
        series knows."""
        found = self.day_hours_recorded(day, counted)
        if found is None:
            return True
        hours = day_hours(day, dt_util.get_default_time_zone())
        return found >= min(24, hours)

    def _usable_days(
        self, key: str, rows: tuple[DailyValue, ...]
    ) -> tuple[DailyValue, ...]:
        """SUM16: the days of a series that no longer answers, only those it
        recorded completely (``final``), as in ``usable``."""
        if self.delivering(key):
            return rows
        return tuple(item for item in rows if item.final)

    def _daily(
        self, measure: Measure, start: date, end: date
    ) -> tuple[DailyValue, ...]:
        if measure.kind == ENVIRONMENTAL:
            return self._environmental_daily(measure, start, end)
        recorded = {
            part: self.ledgers[part].daily(start, end)
            for part in measure.parts
            if part in self.ledgers
        }
        if len(recorded) != len(measure.parts):
            return ()
        # SUM16: a part that no longer answers, only its complete days.
        rows = [self._usable_days(part, recorded[part]) for part in measure.parts]
        if len(rows) == 1:
            return rows[0]
        heater = next(
            (part for part in measure.parts if BY_KEY[part].kind == "eheater"), None
        )
        heater_as_zero = (
            heater is not None
            and measure.kind == "electricity"
            and measure.counter is None
            and self._answered(BY_KEY[heater].path)
        )
        # A heater day left out above (SUM16) is no day without heater data.
        heater_days = (
            {item.day for item in recorded[heater]}
            if heater_as_zero and heater is not None
            else set()
        )
        by_day: dict[date, dict[str, DailyValue]] = {}
        for part, row in zip(measure.parts, rows, strict=True):
            for item in row:
                by_day.setdefault(item.day, {})[part] = item
        found: list[DailyValue] = []
        for day, parts in sorted(by_day.items()):
            if len(parts) != len(rows) and not (
                heater_as_zero
                and set(measure.parts) - set(parts) == {heater}
                and day not in heater_days
            ):
                continue
            items = list(parts.values())
            missing = [part for part, item in parts.items() if item.c <= 0]
            if heater_as_zero and missing == [heater]:
                items = [item for part, item in parts.items() if part != heater]
                missing = []
            found.append(
                DailyValue(
                    day,
                    sum(item.y for item in items),
                    0.0 if missing else sum(item.c for item in items),
                    all(item.final for item in parts.values()),
                    items[0].source
                    if len({item.source for item in items}) == 1
                    else "mixed",
                )
            )
        return tuple(found)

    def _environmental_daily(
        self, measure: Measure, start: date, end: date
    ) -> tuple[DailyValue, ...]:
        """X127: the environmental energy of each day, heat minus electricity
        (the electricity of several parts as its own measure counts it), like
        ``recorded``: a day either has no data for, or with a negative
        difference, is a gap; never a sum of heat and electricity."""
        heat_key, *electricity_parts = measure.parts
        ledger = self.ledgers.get(heat_key)
        if ledger is None or not electricity_parts:
            return ()
        heat = {
            item.day: item
            for item in self._usable_days(heat_key, ledger.daily(start, end))
        }
        electricity = {
            item.day: item
            for item in self._daily(
                replace(
                    measure,
                    kind="electricity",
                    parts=tuple(electricity_parts),
                    primary=RECORDING,
                ),
                start,
                end,
            )
        }
        found: list[DailyValue] = []
        for day in sorted(heat.keys() & electricity.keys()):
            warm, used = heat[day], electricity[day]
            value = warm.y - used.y
            gap = warm.c <= 0 or used.c <= 0 or value < 0
            found.append(
                DailyValue(
                    day,
                    0.0 if gap else value,
                    0.0 if gap else min(warm.c, used.c),
                    warm.final and used.final,
                    warm.source if warm.source == used.source else "mixed",
                )
            )
        return tuple(found)

    # ---------------------------------------------------------- diagnostics
    def diagnostics(self) -> dict[str, object]:
        """Where the reads and the import stand: states, counts and ages,
        never values, dates or identifiers."""
        now = self._now()
        zone = dt_util.get_default_time_zone()
        today = now.astimezone(zone).date()
        last = self.runs[-1] if self.runs else None
        series: dict[str, object] = {}
        for item in ALL_SERIES:
            local = self.local_paths.get(item.path)
            cloud = self.cloud_paths.get(item.path)
            ledger = self.ledgers.get(item.key)
            forbidden = {
                source for source, path in self._forbidden if path == item.path
            }
            if local is None and cloud is None and ledger is None and not forbidden:
                continue
            report: dict[str, object] = {
                "local": "forbidden"
                if (LOCAL, item.path) in self._forbidden
                else (local[0] if local else None),
                "cloud": "forbidden"
                if (CLOUD, item.path) in self._forbidden
                else (cloud[0] if cloud else None),
            }
            if item.path in self.unit_texts:
                # The unit of an answer not taken, of a diagnostic series, or
                # of the last answer taken of a series of mean samples.
                report["unit"] = self.unit_texts[item.path]
            if item.path in self.units_assumed:
                # The last answer named no unit: taken as kWh.
                report["unit_assumed"] = "kWh"
            if item.path in self.mostly_invalid:
                # The last local answer taken: mostly invalid slots (X145).
                report["local_invalid_share"] = round(self.mostly_invalid[item.path], 2)
            if item.path in self.unit_changed:
                # The kind of unit changed: the series was built anew.
                report["unit_changed"] = True
            if ledger is not None:
                if (
                    item.quantity is Quantity.ENERGY
                    and (limit := self._energy_limit(item)) != MAX_KWH_PER_HOUR
                ):
                    # A higher bound than the plant-wide one below.
                    report["plausibility_limit_kwh_per_hour"] = limit
                first = ledger.first_day()
                imp = ledger.imp
                report.update(
                    {
                        "hours_known": len(ledger.hours),
                        "days_known": len(ledger.days),
                        "months_known": len(ledger.months),
                        "days_since_first_value": (today - first).days
                        if first
                        else None,
                        "importing": imp is not None,
                        "import_behind_hours": (
                            max(0, int((now.timestamp() - int(imp["next"])) // 3600))
                            if imp is not None
                            else None
                        ),
                        "days_hours_not_placeable": len(ledger.unplaced),
                        "events": dict(sorted(ledger.stats.items())),
                    }
                )
            series[item.key] = report
        found: dict[str, object] = {}
        source = heat_pump_source(self.coordinator())
        if source is not None:
            # A hybrid system: the heat pump's own series are read too.
            found["heat_pump_source"] = source
            found["heat_pump_source_basis"] = heat_pump_source_basis(self.coordinator())
        if icom_heat_pump(self.coordinator()):
            # A heat pump behind an iCom gateway: its own energy series.
            found["icom_heat_pump"] = True
        return found | {
            "confirmation": "unconfirmed",
            "import_enabled": import_enabled(self.entry),
            "recorder_available": self.recorder_ready(),
            "needed": self.needed(),
            "waiting": self.waiting,
            "plant_offset_differs_from_time_zone": self.offset_mismatch,
            # False: a time zone off the full hour, the import waits.
            "time_zone_on_the_hour": self.time_zone_on_the_hour,
            "local_paths_read_by_days_only": len(self._slow),
            "cloud_paths_left_out": sum(
                1 for until in self._cloud_deferred.values() if until > now.timestamp()
            ),
            # The upper bound per hour that applies to energy values.
            "plausibility_limit_kwh_per_hour": MAX_KWH_PER_HOUR,
            "history_read_since_start": self._full_done,
            "entities_with_value": len(self.published),
            "next_run_in_seconds": (
                max(0, int((self.next_run - now).total_seconds()))
                if self.next_run
                else None
            ),
            "last_run": (
                {key: value for key, value in last.items() if key != "at"}
                | {"seconds_ago": int(now.timestamp() - last["at"])}
                if last
                else None
            ),
            "runs": [
                {
                    "reason": run["reason"],
                    "source": run["source"],
                    "local_reads": run["local_reads"],
                    "cloud_reads": run["cloud_reads"],
                }
                for run in self.runs
            ],
            "series": series,
        }


def _difference(
    heat: PeriodValue | None, electricity: PeriodValue | None
) -> PeriodValue | None:
    """Heat minus electricity of a period (the environmental energy): None
    without both, a gap when either is a gap or the difference is negative
    (no value rather than a wrong one)."""
    if heat is None or electricity is None:
        return None
    combined = combine([heat, electricity])
    if combined is None:
        return None
    value = heat.y - electricity.y
    if heat.gap or electricity.gap or value < 0:
        return replace(combined, y=0.0, c=0.0)
    return replace(combined, y=value, c=1.0)


def _rated_kw(coordinator: object) -> float | None:
    """The nominal output the component table knows for the plant's heat
    generators (the outdoor units' sum, else the heat sources'), or None."""
    if coordinator is None:
        return None
    try:
        from ..heat_generator_sensor import shown_by

        shown = shown_by(coordinator)
        if shown is None:
            return None
        for role in ("outdoor_unit", "heat_source"):
            powers = [
                float(item.power_kw)
                for item in shown.generators
                if item.role == role and item.power_kw is not None
            ]
            if powers:
                return sum(powers)
    except Exception:  # the bound falls back to the fixed one
        return None
    return None


def _boiler_plant(coordinator: object) -> bool:
    """A plant with a boiler: plant kind boiler or a hybrid system."""
    if coordinator is None:
        return False
    try:
        from ..plant_inputs import current_plant

        plant = current_plant(coordinator)
    except Exception:  # without a plant kind, the heat pump's bound
        return False
    return plant is not None and (plant.plant_kind == "boiler" or bool(plant.hybrid))


def _unit_text(value: object) -> str | None:
    """The unit an answer named, as it was written (at most 16 characters);
    None without one or with a character that cannot be printed."""
    if not isinstance(value, str) or not value or not value.isprintable():
        return None
    return value[:UNIT_TEXT_LENGTH]


def without_value(parsed: Parsed) -> bool:
    """An answer in which no slot is a valid value (X140): nothing taken and
    at least one slot that is no pair of numbers. An empty answer, gaps and
    slots of another form (``count_form``) are no such answer."""
    return not parsed.samples and parsed.issues.get("invalid_value", 0) > 0


def invalid_share(parsed: Parsed) -> float:
    """The share of an answer's slots that is no valid value (X145): the
    ``invalid_value`` slots of all slots (taken, gaps included, invalid and
    of another form); 0 for an empty answer."""
    invalid = parsed.issues.get("invalid_value", 0)
    slots = len(parsed.samples) + invalid + parsed.issues.get("count_form", 0)
    return invalid / slots if slots else 0.0


def _paths(value: object) -> dict[str, list[Any]]:
    if not isinstance(value, dict):
        return {}
    return {
        key: item
        for key, item in value.items()
        if key in BY_PATH
        and isinstance(item, list)
        and len(item) == 2
        and item[0] in ("ok", "missing", "unit", "failed", INVALID)
        and isinstance(item[1], int | float)
    }


def on_the_hour(now: datetime, zone: tzinfo) -> bool:
    """Whether local midnight and the hours of ``zone`` fall on full UTC
    hours (not in zones with a half-hour or 45-minute offset)."""
    today = now.astimezone(zone).date()
    return all(
        (offset := moment.utcoffset()) is not None
        and offset.total_seconds() % HOUR == 0
        for moment in (now.astimezone(zone), local_midnight(today, zone))
    )


def clears_ranges(instance: Any) -> bool:
    """Whether the recorder clears a time range of a statistic (Home
    Assistant 2026.11 on); before, it clears whole statistics only."""
    try:
        parameters = inspect.signature(instance.async_clear_statistics).parameters
    except TypeError, ValueError:
        return False
    return "start_time" in parameters and "end_time" in parameters


def _earlier_import(
    hass: HomeAssistant, wanted: str, start: datetime
) -> tuple[float, list[int], bool]:
    """What an earlier import left: the sum just before ``start`` (a new
    entry or a lost state continues it), the starts of its rows from
    ``start`` on (written again) and whether it has rows before."""
    from homeassistant.components.recorder.statistics import (
        get_last_statistics,
        statistics_during_period,
    )

    last = get_last_statistics(hass, 1, wanted, False, {"sum"}).get(wanted)
    if not last:
        return 0.0, [], False
    row = last[0]
    existing: list[int] = []
    if row["start"] >= start.timestamp():
        # Rows of the earlier import overlap (the plant keeps about a year
        # and a half).
        found = statistics_during_period(
            hass,
            start - timedelta(days=800),
            None,
            {wanted},
            "hour",
            None,
            {"sum"},
        ).get(wanted)
        rows = list(found or ())
        before = [item for item in rows if item["start"] < start.timestamp()]
        existing = sorted(
            int(item["start"]) for item in rows if item["start"] >= start.timestamp()
        )
        if not before:
            return 0.0, existing, False
        row = before[-1]
    total = row.get("sum")
    return (float(total) if isinstance(total, int | float) else 0.0), existing, True


def _rows_from(hass: HomeAssistant, wanted: str, start: int) -> list[int]:
    """The starts of a statistic's rows from ``start`` (UTC seconds) on."""
    from homeassistant.components.recorder.statistics import statistics_during_period

    found = statistics_during_period(
        hass,
        datetime.fromtimestamp(start, UTC),
        None,
        {wanted},
        "hour",
        None,
        {"sum"},
    ).get(wanted)
    return [int(item["start"]) for item in found or ()]


async def async_imported_statistics(hass: HomeAssistant, digest: str) -> list[str]:
    """The imported statistics of a gateway that the recorder has."""
    from homeassistant.components.recorder.statistics import (
        async_list_statistic_ids,
    )

    known = {statistic_id(digest, series) for series in ALL_SERIES}
    listed = await async_list_statistic_ids(hass)
    return sorted(
        str(item["statistic_id"])
        for item in listed
        if item.get("statistic_id") in known
    )


async def async_offer_statistics_removal(hass: HomeAssistant, gateway_id: str) -> None:
    """After the last entry of a gateway was removed: offer to delete its
    imported statistics (a repair, until the next restart), as the options
    that delete them are gone with the entry."""
    if "recorder" not in hass.config.components:
        return
    digest = await async_gateway_digest(hass, gateway_id)
    found = await async_imported_statistics(hass, digest)
    if not found:
        return
    ir.async_create_issue(
        hass,
        DOMAIN,
        statistics_issue_id(digest),
        is_fixable=True,
        is_persistent=False,
        severity=ir.IssueSeverity.WARNING,
        translation_key="recordings_statistics_left",
        translation_placeholders={"count": str(len(found))},
        data={"digest": digest},
    )


async def async_remove_recordings_store(
    hass: HomeAssistant, entry_id: str, gateway_id: str
) -> None:
    """Delete the stored recordings of a removed entry's gateway. Imported
    statistics stay, as Home Assistant keeps them (options: delete; after
    the removal a repair offers it)."""
    digest = await async_gateway_digest(hass, gateway_id)
    await Store[dict[str, Any]](
        hass, STORE_VERSION, store_key(entry_id, digest), private=True
    ).async_remove()


# ------------------------------------------------------------- registry
def manager_for(
    coordinator: BoschBuderusDataUpdateCoordinator,
) -> RecordingsManager | None:
    """The manager of a coordinator's gateway, started on first use."""
    entry = coordinator.config_entry
    if entry is None or entry.state not in (
        ConfigEntryState.SETUP_IN_PROGRESS,
        ConfigEntryState.LOADED,
    ):
        # Only for an entry being set up or running: its unload stops the
        # reads and their timers.
        return None
    hass = coordinator.hass
    managers = hass.data.setdefault(_MANAGERS, {})
    key = (entry.entry_id, coordinator.gateway.gateway_id)
    manager = managers.get(key)
    if manager is None or manager.stopped:
        manager = managers[key] = RecordingsManager(hass, entry, key[1])
        entry.async_on_unload(manager.async_close)
        entry.async_create_background_task(
            hass, manager.async_start(), "bosch_buderus_heating_recordings_start"
        )
    manager.attach(coordinator)
    return manager


def managers_of(hass: HomeAssistant, entry_id: str) -> list[RecordingsManager]:
    return [
        manager
        for (owner, _), manager in hass.data.get(_MANAGERS, {}).items()
        if owner == entry_id
    ]


def manager_of_gateway(
    hass: HomeAssistant, gateway_id: str
) -> RecordingsManager | None:
    return next(
        (
            manager
            for (_, gateway), manager in hass.data.get(_MANAGERS, {}).items()
            if gateway == gateway_id and not manager.stopped
        ),
        None,
    )
