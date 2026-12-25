"""CT-G05: the energy history of an RRC 2.0 room controller as statistics.

One ``EnergyHistory`` per coordinator reads the history with
``rrc_energy.run_cycle`` and adds each day as an external statistic of Home
Assistant's recorder: the energy values as running sums in kWh, the outdoor
temperature as a daily mean. Nothing becomes the state of an entity (P39),
and nothing is added to the energy dashboard by itself.

Load on the cloud: a cycle at most every ``CADENCE`` (3 h), the first one
``START_DELAY`` after the start, at most ``rrc_energy.MAX_REQUESTS``
requests each. The shared transport may repeat one of them once after a
5xx answer or a timeout, so a cycle makes at most twice that many HTTP
attempts. A cycle waits while the coordinator has no cloud (sign-in,
pause, rate limit, outage); a rate limit answered to the history pauses
the whole cloud access like any other. Where the import stands is stored
privately per gateway, so a restart neither reads again nor waits less.
The statistic IDs and the name of that store carry a keyed digest of the
gateway (``async_gateway_digest``), never its identifier.
An empty import state (a new entry, an unreadable store) first reads the
last recorded row of every statistic and continues from there.

Gas is imported in kWh whatever unit the controller shows (P14.1); a first
filling reads the whole history (P14.2) and, once after the update and
whenever the correction factor changes, the history is read again and every
sum is written anew, continuing from a recorded row before its first day
(``_replace``). Completed days with hourly values are written hour by hour
(P14.6). The costs of the electricity and fuel values are statistics of
their own in the currency the controller names, else the one of Home
Assistant (P14.8).

Everything is expected, untested on real hardware (W5-E1).
"""

from __future__ import annotations

import hashlib
import hmac
import logging
import re
from bisect import bisect_right
from collections.abc import Callable, Mapping
from datetime import date, datetime, time, timedelta, tzinfo
from typing import TYPE_CHECKING, Any, Final
from weakref import WeakKeyDictionary

from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.helpers import instance_id
from homeassistant.helpers.event import async_track_point_in_utc_time
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from .const import DOMAIN
from .hybrid_controls import (
    ELECTRICITY_PATH as HYBRID_ELECTRICITY_PATH,
)
from .hybrid_controls import (
    GAS_PATH as HYBRID_GAS_PATH,
)
from .hybrid_controls import (
    OIL_PATH as HYBRID_OIL_PATH,
)
from .hybrid_controls import (
    heat_source_fuel,
)
from .log_helpers import log_failure
from .name_translations import name_part
from .pointt import Resource, ResourceError, UnexpectedHttpStatus
from .rrc_contract_energy import decode_currency
from .rrc_energy import (
    COST_GROUPS,
    ENTRIES_PATH,
    FIRMWARE_PATH,
    GAS_UNIT_PATH,
    HEAT_SOURCE_TYPE_PATH,
    HISTORY_PATH,
    HOURLY_PATH,
    KEY_BY_SLUG,
    KEYS,
    EnergyKey,
    HistoryRefused,
    HistoryState,
    Rows,
    continue_from,
    cost_slug,
    fuel_per_kwh,
    history_items,
    hourly_page,
    run_cycle,
    valid_price,
)
from .write_policies import context_of

if TYPE_CHECKING:
    from .coordinator import BoschBuderusDataUpdateCoordinator

_LOGGER = logging.getLogger(__name__)

CADENCE: Final = timedelta(hours=3)
START_DELAY: Final = timedelta(minutes=15)
# Waiting for the cloud, the recorder or the controller's recognition.
RETRY_DELAY: Final = timedelta(hours=1)
STORE_VERSION: Final = 1
# U1/P14.5-P14.9: the settings of the energy view (``rrc_contract_energy``).
OFFSET_PATH: Final = "/energy/offset"
ELECTRICITY_PRICE_PATH: Final = "/energy/electricity/price"
GAS_PRICE_PATH: Final = "/energy/gas/price"
GAS_TYPE_PATH: Final = "/energy/gas/type"
CURRENCY_PATH: Final = "/energy/currency"
# Every statistic of the import: the history values and their costs.
STATISTIC_SLUGS: Final = (
    *(key.slug for key in KEYS),
    *(cost_slug(slug) for slug in COST_GROUPS),
)
_HISTORIES: WeakKeyDictionary[BoschBuderusDataUpdateCoordinator, EnergyHistory] = (
    WeakKeyDictionary()
)


def statistic_name(key: EnergyKey, language: str) -> str:
    """The name of one statistic in the Home Assistant system language."""
    return name_part(language, key.name_key)


def _text(resource: Resource | None) -> str | None:
    if resource is None or not resource.has_value:
        return None
    return resource.value if isinstance(resource.value, str) else None


def _is_hybrid(resources: Mapping[str, Resource]) -> bool:
    text = _text(resources.get(HEAT_SOURCE_TYPE_PATH))
    return text is not None and re.sub(r"[^a-z]", "", text.casefold()).startswith(
        "hybrid"
    )


def energy_prices(
    resources: Mapping[str, Resource], gas_unit: str | None
) -> dict[str, float]:
    """P14.8: the price per kWh of electricity and of fuel now.

    A hybrid plant (heat source type ``Hybrid…``) prices with its energy
    tariffs, the fuel by the heat source type: oil per litre, gas per kWh
    whatever gas unit the energy view shows. Any other plant prices with
    the prices of the energy view; its fuel price is for the gas unit the
    controller shows, so one kWh is converted to that unit first
    (``fuel_per_kwh``). A missing or implausible price, or a unit that
    cannot be converted, leaves that group out.
    """
    hybrid = _is_hybrid(resources)
    if hybrid:
        fuel = "oil" if heat_source_fuel(resources) == "oil" else "gas"
        electricity = resources.get(HYBRID_ELECTRICITY_PATH)
        fuel_price = resources.get(
            HYBRID_OIL_PATH if fuel == "oil" else HYBRID_GAS_PATH
        )
    else:
        fuel = "gas"
        electricity = resources.get(ELECTRICITY_PRICE_PATH)
        fuel_price = resources.get(GAS_PRICE_PATH)
    prices: dict[str, float] = {}
    for group, resource in (("electricity", electricity), ("fuel", fuel_price)):
        if resource is None or not resource.has_value:
            continue
        price = valid_price(resource.value)
        if price is None:
            continue
        if group == "fuel" and not (hybrid and fuel == "gas"):
            factor = fuel_per_kwh(gas_unit, _text(resources.get(GAS_TYPE_PATH)), fuel)
            if factor is None:
                continue
            price = price * factor
        prices[group] = price
    return prices


def energy_currency(
    resources: Mapping[str, Resource], fallback: str
) -> tuple[str, str]:
    """The currency of the costs and where it comes from: the controller
    (``/energy/currency``) or Home Assistant's own."""
    resource = resources.get(CURRENCY_PATH)
    text = decode_currency(resource.value) if resource and resource.has_value else None
    if text is not None:
        return text, "controller"
    return fallback, "home_assistant"


def energy_offset(
    resources: Mapping[str, Resource],
) -> tuple[object, float | None, float | None] | None:
    """P14.7: the correction factor as read (value, minimum, maximum), or
    None while it is not read."""
    resource = resources.get(OFFSET_PATH)
    if resource is None or not resource.has_value:
        return None
    metadata = resource.metadata
    return resource.value, metadata.minimum, metadata.maximum


def gateway_digest(key: str, gateway_id: str) -> str:
    """A stable token of a gateway that names no identifier.

    HMAC-SHA256 of the gateway ID keyed with ``key``, the instance ID of this
    Home Assistant: without it the ID cannot be found back from the
    database or an export alone by hashing candidate IDs.
    """
    return hmac.new(key.encode(), gateway_id.encode(), hashlib.sha256).hexdigest()[:16]


async def async_gateway_digest(hass: HomeAssistant, gateway_id: str) -> str:
    """``gateway_digest`` with this installation's key.

    The instance ID stays the same when the entry is added again and comes
    back with a restored backup, so the statistics go on.
    """
    return gateway_digest(await instance_id.async_get(hass), gateway_id)


def _unkeyed_digest(gateway_id: str) -> str:
    """The plain digest of earlier test builds; only to remove their files."""
    return hashlib.sha256(gateway_id.encode()).hexdigest()[:16]


def energy_store_key(entry_id: str, digest: str) -> str:
    """The private import state of one gateway, by its ``gateway_digest``."""
    return f"{DOMAIN}.rrc_energy.{entry_id}.{digest}"


def statistic_id(digest: str, slug: str) -> str:
    """``bosch_buderus_heating:rrc_<digest>_<slug>``, by its ``gateway_digest``."""
    return f"{DOMAIN}:rrc_{digest[:12]}_{slug}"


def _store(hass: HomeAssistant, key: str) -> Store[dict[str, Any]]:
    return Store[dict[str, Any]](hass, STORE_VERSION, key, private=True)


async def async_remove_energy_store(
    hass: HomeAssistant, entry_id: str, gateway_id: str
) -> None:
    """Delete the import state of one gateway of a removed entry (STORE-5),
    also one named by the plain digest of earlier test builds."""
    digest = await async_gateway_digest(hass, gateway_id)
    for name in (digest, _unkeyed_digest(gateway_id)):
        await _store(hass, energy_store_key(entry_id, name)).async_remove()


def row_day(start: float, zone: tzinfo) -> date:
    """The day of a row written by ``day_start`` or ``row_start``: a daily
    row and every hourly one, also the last hour of a day and in a zone a
    half or three quarters of an hour off the UTC hours."""
    return (
        (dt_util.utc_from_timestamp(start) + timedelta(minutes=30))
        .astimezone(zone)
        .date()
    )


async def async_last_rows(
    hass: HomeAssistant, digest: str, zone: tzinfo
) -> dict[str, tuple[date, float | None]]:
    """The last recorded row of every history statistic: its day and sum."""
    from homeassistant.components.recorder.statistics import get_last_statistics
    from homeassistant.helpers.recorder import get_instance

    instance = get_instance(hass)
    found: dict[str, tuple[date, float | None]] = {}
    for slug in STATISTIC_SLUGS:
        wanted = statistic_id(digest, slug)
        temperature = slug in KEY_BY_SLUG and KEY_BY_SLUG[slug].kind == "temperature"
        rows = await instance.async_add_executor_job(
            get_last_statistics,
            hass,
            1,
            wanted,
            False,
            {"mean"} if temperature else {"sum"},
        )
        for row in rows.get(wanted, ()):
            start = row.get("start")
            if isinstance(start, int | float):
                total = row.get("sum")
                found[slug] = (
                    row_day(start, zone),
                    float(total) if isinstance(total, int | float) else None,
                )
    return found


def day_start(day: date, zone: tzinfo) -> datetime:
    """Local midnight of a day as the top of its UTC hour.

    The recorder takes rows only at the top of an hour; in a zone with a
    half-hour offset the row starts at the hour before local midnight.
    """
    start = datetime.combine(day, time(0), tzinfo=zone).astimezone(dt_util.UTC)
    return start.replace(minute=0, second=0, microsecond=0)


def row_start(day: date, zone: tzinfo) -> datetime:
    """The start of a row: ``day_start`` of a day, or the top of the UTC
    hour of a local hour (P14.6, a naive local datetime). A local hour that
    does not exist (the start of summer time) falls on the next one. A start
    with its own time zone (a recorded row) is taken as it is."""
    if not isinstance(day, datetime):
        return day_start(day, zone)
    start = day if day.tzinfo is not None else day.replace(tzinfo=zone)
    return start.astimezone(dt_util.UTC).replace(minute=0, second=0, microsecond=0)


def _recorded_start(value: object) -> datetime | None:
    """The start of a recorded row (a timestamp or a datetime) in UTC."""
    if isinstance(value, datetime):
        return value.astimezone(dt_util.UTC)
    if isinstance(value, int | float) and not isinstance(value, bool):
        return dt_util.utc_from_timestamp(value)
    return None


class _CloudSource:
    """The reads of a cycle through the coordinator's client."""

    def __init__(self, coordinator: BoschBuderusDataUpdateCoordinator) -> None:
        self._client = coordinator.app_client
        self._gateway_id = coordinator.gateway.gateway_id

    async def entries(self) -> int | None:
        resource = await self._client.get_resource(self._gateway_id, ENTRIES_PATH)
        value = resource.value
        if isinstance(value, bool) or not isinstance(value, int | float):
            return None
        if value != value or value < 0 or int(value) != value:
            return None
        return int(value)

    async def page(self, query: Mapping[str, str | int]) -> list[object]:
        try:
            if query:
                resource = await self._client.get_resource_query(
                    self._gateway_id, HISTORY_PATH, query
                )
            else:
                resource = await self._client.get_resource(
                    self._gateway_id, HISTORY_PATH
                )
        except ResourceError as err:
            if err.status in (400, 404):
                raise HistoryRefused(f"HTTP {err.status}") from err
            raise
        except UnexpectedHttpStatus as err:
            if err.status == 400:
                raise HistoryRefused("HTTP 400") from err
            raise
        return history_items(resource.value, resource.values)

    async def gas_unit(self) -> str | None:
        resource = await self._client.get_resource(self._gateway_id, GAS_UNIT_PATH)
        return resource.value if isinstance(resource.value, str) else None

    async def heat_source_type(self) -> str | None:
        resource = await self._client.get_resource(
            self._gateway_id, HEAT_SOURCE_TYPE_PATH
        )
        return resource.value if isinstance(resource.value, str) else None

    async def hourly(self, after: int | None) -> tuple[list[object], int | None]:
        try:
            payload = await self._client.get_resource_payload(
                self._gateway_id,
                HOURLY_PATH,
                {"next": after} if after is not None else None,
            )
        except ResourceError as err:
            if err.status in (400, 404):
                raise HistoryRefused(f"HTTP {err.status}") from err
            raise
        except UnexpectedHttpStatus as err:
            if err.status == 400:
                raise HistoryRefused("HTTP 400") from err
            raise
        return hourly_page(payload)


class EnergyHistory:
    """The history import of one RRC controller."""

    def __init__(
        self,
        coordinator: BoschBuderusDataUpdateCoordinator,
        *,
        now: Callable[[], datetime] = dt_util.utcnow,
    ) -> None:
        self._coordinator = coordinator
        self._hass: HomeAssistant = coordinator.hass
        entry = coordinator.config_entry
        self._entry_id = entry.entry_id if entry is not None else "none"
        self._gateway_id = coordinator.gateway.gateway_id
        # Both follow from the keyed digest, known once started.
        self._digest = ""
        self._store: Store[dict[str, Any]] | None = None
        self._now = now
        self.state = HistoryState()
        self._loaded = False
        self._unsub: CALLBACK_TYPE | None = None
        self._running = False
        self._stopped = False
        self.waiting: str | None = "not_started"
        # P14.8: what the last cycle priced with (groups, currency source).
        self.price_groups: tuple[str, ...] = ()
        self.currency_source: str | None = None
        # P14.3: called after every cycle that ran (the calculated values).
        self.cycle_listeners: list[Callable[[], None]] = []

    # ------------------------------------------------------------ lifecycle
    async def async_start(self) -> None:
        self._digest = await async_gateway_digest(self._hass, self._gateway_id)
        self._store = _store(self._hass, energy_store_key(self._entry_id, self._digest))
        legacy = energy_store_key(self._entry_id, _unkeyed_digest(self._gateway_id))
        try:
            # A state named by the plain digest of an earlier test build.
            await _store(self._hass, legacy).async_remove()
        except OSError:  # pragma: no cover - left for the next start
            _LOGGER.debug("An earlier energy import state could not be removed")
        try:
            self.state = HistoryState.from_dict(await self._store.async_load())
        except Exception as err:
            log_failure(
                _LOGGER,
                logging.WARNING,
                "The stored energy history import could not be read",
                error=err,
            )
            self.state = HistoryState()
        self._loaded = True
        if self._stopped:
            return
        earliest = self._now() + START_DELAY
        due = self.state.next_due
        self._schedule(due if due is not None and due > earliest else earliest)

    @callback
    def stop(self) -> None:
        self._stopped = True
        if self._unsub is not None:
            self._unsub()
            self._unsub = None
        # The import refers to its coordinator, so the registry would keep
        # an unloaded coordinator alive: it leaves the registry here.
        if _HISTORIES.get(self._coordinator) is self:
            del _HISTORIES[self._coordinator]

    @callback
    def _schedule(self, when: datetime) -> None:
        if self._stopped:
            return
        if self._unsub is not None:
            self._unsub()
        self.state.next_due = when
        self._unsub = async_track_point_in_utc_time(self._hass, self._due, when)

    @callback
    def _due(self, _now: datetime) -> None:
        self._unsub = None
        if self._stopped or self._running:
            return
        entry = self._coordinator.config_entry
        coroutine = self.async_run()
        if entry is not None:
            entry.async_create_background_task(
                self._hass, coroutine, "bosch_buderus_heating_rrc_energy"
            )
        else:  # pragma: no cover - a coordinator always has its entry
            self._hass.async_create_background_task(
                coroutine, "bosch_buderus_heating_rrc_energy"
            )

    # ---------------------------------------------------------------- cycle
    def _blocked(self) -> str | None:
        """Why no cycle may read now, or None."""
        coordinator = self._coordinator
        if not context_of(coordinator).rrc_plant:
            return "not_rrc"  # S11: only on a recognised controller
        if "recorder" not in self._hass.config.components:
            return "recorder_unavailable"
        if coordinator.cloud_unavailable():
            return "cloud_unavailable"
        return None

    async def async_run(self) -> None:
        """One cycle now (also from tests), then the next one is planned."""
        if self._running or self._stopped or not self._loaded:
            return
        self._running = True
        now = self._now()
        try:
            if (blocked := self._blocked()) is not None:
                self.waiting = blocked
                self._schedule(now + RETRY_DELAY)
                return
            self.waiting = None
            zone = dt_util.get_default_time_zone()
            state = self.state
            if state.last_day is None and not state.statistics_checked:
                # SYSTEM-05: the statistics may be older than this state.
                try:
                    last_rows = await async_last_rows(self._hass, self._digest, zone)
                except Exception as err:
                    log_failure(
                        _LOGGER,
                        logging.WARNING,
                        "The recorded energy history could not be read",
                        error=err,
                    )
                    self.waiting = "statistics_unreadable"
                    self._schedule(now + RETRY_DELAY)
                    return
                continue_from(state, last_rows)
            today = now.astimezone(zone).date()
            resources = self._coordinator.resources
            currency, self.currency_source = energy_currency(
                resources, self._hass.config.currency
            )

            def prices(gas_unit: str | None) -> dict[str, float]:
                # Asked once the gas unit of this cycle is known.
                found = energy_prices(resources, gas_unit)
                self.price_groups = tuple(sorted(found))
                return found

            async def replace(rows: Rows) -> Mapping[str, float]:
                return await self._replace(rows, zone, currency)

            result = await run_cycle(
                state,
                _CloudSource(self._coordinator),
                today=today,
                now=now,
                firmware=self._resource_text(FIRMWARE_PATH),
                write=lambda rows: self._write(rows, zone, currency),
                heat_source_type=self._resource_text(HEAT_SOURCE_TYPE_PATH),
                offset=energy_offset(resources),
                prices=prices,
                replace=replace,
            )
            if result.retry_after is not None or result.reason == "rate_limited":
                # The whole cloud access pauses, as for every other answer.
                backoff = getattr(self._coordinator.client, "backoff", None)
                if backoff is not None:
                    backoff.activate(result.retry_after)
            delay = CADENCE
            if result.defer is not None:
                delay = max(delay, result.defer)
            if result.retry_after is not None:
                delay = max(delay, timedelta(seconds=result.retry_after))
            self._schedule(now + delay)
            for listener in tuple(self.cycle_listeners):
                listener()
        except Exception as err:
            log_failure(
                _LOGGER,
                logging.WARNING,
                "The energy history import failed",
                error=err,
            )
            self.state.reason = "import_failed"
            self._schedule(now + CADENCE)
        finally:
            self._running = False
            await self._save()

    def _resource_text(self, path: str) -> str | None:
        resource = self._coordinator.resources.get(path)
        if resource is None or not isinstance(resource.value, str):
            return None
        return resource.value

    async def _save(self) -> None:
        if self._store is None:  # pragma: no cover - a cycle runs once started
            return
        try:
            await self._store.async_save(self.state.to_dict())
        except Exception as err:
            log_failure(
                _LOGGER,
                logging.WARNING,
                "The energy history import could not be stored",
                error=err,
            )

    def _write(self, rows: Rows, zone: tzinfo, currency: str) -> None:
        """Add the rows of one answer to the recorder."""
        from homeassistant.components.recorder.models import (
            StatisticData,
            StatisticMeanType,
            StatisticMetaData,
        )
        from homeassistant.components.recorder.statistics import (
            async_add_external_statistics,
        )

        language = self._hass.config.language
        for slug, items in rows.items():
            if not items:
                continue
            key = KEY_BY_SLUG.get(slug)
            temperature = key is not None and key.kind == "temperature"
            if key is not None:
                name = statistic_name(key, language)
                unit: str | None = "°C" if temperature else "kWh"
                unit_class: str | None = "temperature" if temperature else "energy"
            else:  # P14.8: the costs of a value, in the currency
                name = name_part(language, f"name_part_energy_history_{slug}")
                unit, unit_class = currency, None
            metadata = StatisticMetaData(
                mean_type=(
                    StatisticMeanType.ARITHMETIC
                    if temperature
                    else StatisticMeanType.NONE
                ),
                has_sum=not temperature,
                name=name,
                source=DOMAIN,
                statistic_id=statistic_id(self._digest, slug),
                unit_class=unit_class,
                unit_of_measurement=unit,
            )
            # Two local hours on one UTC hour (summer time): the later wins.
            by_start: dict[datetime, float] = {}
            for day, value in items:
                by_start[row_start(day, zone)] = value
            statistics = [
                StatisticData(start=start, mean=value, min=value, max=value)
                if temperature
                else StatisticData(start=start, sum=value, state=value)
                for start, value in sorted(by_start.items())
            ]
            async_add_external_statistics(self._hass, metadata, statistics)

    async def _replace(
        self, rows: Rows, zone: tzinfo, currency: str
    ) -> Mapping[str, float]:
        """Write the rows of a second reading in place of the recorded ones.

        Each sum continues from the recorded row before its first day (a day
        the controller no longer keeps), so no sum runs backwards; without
        such a row it starts at zero. A recorded row after that the new rows
        leave out (an hour of a day now written as one row, a day the
        controller no longer has) gets the new sum before it, so no row keeps
        a sum of the earlier import. The rows of a statistic go to the
        recorder in one import.
        """
        from homeassistant.components.recorder.statistics import (
            statistics_during_period,
        )
        from homeassistant.helpers.recorder import get_instance

        instance = get_instance(self._hass)
        baselines: dict[str, float] = {}
        shifted: Rows = {}
        for slug, items in rows.items():
            if not items:
                continue
            key = KEY_BY_SLUG.get(slug)
            if key is not None and key.kind == "temperature":
                shifted[slug] = items
                continue
            wanted = statistic_id(self._digest, slug)
            found = await instance.async_add_executor_job(
                statistics_during_period,
                self._hass,
                datetime(2000, 1, 1, tzinfo=dt_util.UTC),
                None,
                {wanted},
                "hour",
                None,
                {"sum"},
            )
            recorded = [
                (start, float(total))
                for row in found.get(wanted, ())
                if (start := _recorded_start(row.get("start"))) is not None
                and isinstance(total := row.get("sum"), int | float)
            ]
            first = min(row_start(day, zone) for day, _value in items)
            earlier = [total for start, total in recorded if start < first]
            baseline = earlier[-1] if earlier else 0.0
            if baseline:
                baselines[slug] = baseline
            new = {
                row_start(day, zone): round(value + baseline, 6) for day, value in items
            }
            starts = sorted(new)
            for start, _total in recorded:
                if start >= first and start not in new:
                    before = starts[bisect_right(starts, start) - 1]
                    new[start] = new[before]
            shifted[slug] = sorted(new.items())
        self._write(shifted, zone, currency)
        return baselines

    # ---------------------------------------------------------- diagnostics
    def diagnostics(self) -> dict[str, object]:
        """S12: where the import stands, without values, dates or names."""
        state = self.state
        today = dt_util.as_local(self._now()).date()
        since = state.heat_source_unreadable_since
        return {
            "confirmation": "unconfirmed",
            "waiting": self.waiting,
            "mode": state.mode,
            "form_switched": state.switched,
            "unsupported": state.unsupported,
            "reason": state.reason,
            "cycles": state.cycles,
            "last_cycle_requests": state.last_requests,
            "imported_days": state.imported_days,
            "days_behind": (today - state.last_day).days if state.last_day else None,
            "statistics": sorted(state.active),
            # P14.2: whether a first filling has reached the running day, and
            # the age of the oldest imported day (a number, never a date).
            "first_fill_complete": state.caught_up,
            "oldest_day_age_days": (
                (today - state.first_day).days if state.first_day else None
            ),
            # P14.1/P14.2/P14.7: the second reading of the whole history.
            "reload": {
                "done": state.reloaded,
                "running": state.rebuild is not None,
                "reason": state.rebuild_reason,
                "days_read": (
                    state.rebuild.imported_days if state.rebuild is not None else 0
                ),
                "completed": state.rebuilds,
            },
            # P14.7: the correction factor applied to the boiler values.
            "offset_applied_percent": state.offset_percent,
            "offset_invalid": state.offset_invalid,
            # P14.8: which prices the costs use, never a price.
            "costs": {
                "statistics": sorted(cost_slug(slug) for slug in state.cost_active),
                "price_groups": list(self.price_groups),
                "currency_source": self.currency_source,
                "reason": None if self.price_groups else "price_missing",
            },
            # P14.6: the hourly values.
            "hourly_days": len(state.hourly),
            "hourly_pages_last_cycle": state.hourly_pages,
            # Days of the last hourly read whose hours did not add up to
            # their daily value: they stay one row each.
            "hourly_mismatch_days": state.hourly_mismatches,
            "hourly_reason": "hourly_mismatch" if state.hourly_mismatches else None,
            "hourly_refused": state.hourly_refused is not None,
            # X96: the budget ended between two hourly pages; the next cycle
            # goes on there.
            "hourly_resume_pending": state.hourly_resume is not None,
            # Days with older keys wait for the plant type: since how long
            # it has been answered with 5xx (a duration, never a date).
            "heat_source_type_unreadable_seconds": (
                max(0, int((self._now() - since).total_seconds()))
                if since is not None
                else None
            ),
            "heat_source_type_failed_cycles": state.heat_source_errors,
            "gas_unit_confirmed": state.gas_unit_confirmed,
            # P14.1: the unit the controller shows, as a token only.
            "gas_unit": state.gas_unit,
            "invalid_records": state.invalid_records,
            "records_seen": state.records_seen,
            "changes_outside_window": state.old_changes,
            "next_cycle_in_seconds": (
                max(0, int((state.next_due - self._now()).total_seconds()))
                if state.next_due is not None
                else None
            ),
        }


def track(
    on_unload: Callable[[Callable[[], None]], None],
    coordinator: BoschBuderusDataUpdateCoordinator,
) -> EnergyHistory:
    """Start the import of one coordinator; a previous one stops."""
    if (previous := _HISTORIES.get(coordinator)) is not None:
        previous.stop()
    history = EnergyHistory(coordinator)
    _HISTORIES[coordinator] = history
    on_unload(history.stop)
    coordinator.hass.async_create_task(
        history.async_start(), "bosch_buderus_heating_rrc_energy_start"
    )
    return history


def history_of(
    coordinator: BoschBuderusDataUpdateCoordinator,
) -> EnergyHistory | None:
    return _HISTORIES.get(coordinator)


def diagnostics(coordinator: BoschBuderusDataUpdateCoordinator) -> dict[str, object]:
    """The import's report for ``rrc_features`` (an RRC controller only)."""
    history = _HISTORIES.get(coordinator)
    if history is None:
        return {"confirmation": "unconfirmed", "waiting": "not_started"}
    return history.diagnostics()
