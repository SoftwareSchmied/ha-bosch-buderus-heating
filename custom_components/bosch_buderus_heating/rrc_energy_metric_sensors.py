"""P14.3: calculated values of a room controller's energy history as sensors.

COP per period (total, heating, hot water, cooling), boiler efficiency
(total, heating, hot water) and the heat pump's share of a hybrid system,
each for this and the previous month and year, on the controller's own
device (an RRC 2.0 controller only, S11). The sums of a period come from the
statistics the history import has recorded (``rrc_energy_statistics``), so
no extra request goes to the cloud. They are read again after every import
cycle and at the start of a new day; until the first reading the reason is
``history_loading``. A value exists only once its history values do
(``rrc_energy_metrics.available_metrics``). The formulas are in
``rrc_energy_metrics``; the values rest on history values expected to be
kWh.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable, Mapping
from datetime import date, datetime
from typing import TYPE_CHECKING, Final
from weakref import WeakKeyDictionary

from homeassistant.components.sensor import SensorEntity, SensorStateClass
from homeassistant.const import PERCENTAGE, Platform
from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.event import async_track_time_change
from homeassistant.util import dt as dt_util

from . import rrc_energy_statistics
from .device import device_info_for_resource
from .i18n import localize
from .log_helpers import log_failure
from .rrc_energy_metrics import (
    HISTORY_LOADING,
    PERIODS,
    SLUGS,
    MetricKey,
    available_metrics,
    metric_values,
    period_attributes,
    period_bounds,
)
from .write_policies import context_of

if TYPE_CHECKING:
    from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

    from .coordinator import BoschBuderusDataUpdateCoordinator
    from .platform_scope import DiscoveryLifecycle
    from .rrc_platforms import Tracker

_LOGGER = logging.getLogger(__name__)

# The device and the start of the unique IDs: the energy history.
PATH: Final = "/energy/history"
_KEY: Final = "energy:history"
# Waiting at most this long for the recorder to store an import cycle.
_COMMIT_WAIT: Final = 300.0
_ENGINES: WeakKeyDictionary[BoschBuderusDataUpdateCoordinator, MetricsEngine] = (
    WeakKeyDictionary()
)


def _read_sums(
    hass: HomeAssistant,
    ids: Mapping[str, str],
    bounds: Mapping[str, tuple[datetime, datetime]],
) -> dict[str, dict[str, float | None]]:
    """The change of every statistic in every period (recorder executor).

    The rows are days (or hours) with gaps, so a period's change is the sum
    of the last row before its end less the sum of the last row before its
    start; each of them is the change from the very beginning up to that
    moment. A statistic without a row before the end has no value.
    """
    from homeassistant.components.recorder.statistics import statistic_during_period

    known: dict[tuple[str, datetime], float | None] = {}

    def sum_before(statistic: str, moment: datetime) -> float | None:
        if (statistic, moment) not in known:
            change = statistic_during_period(
                hass, None, moment, statistic, {"change"}, None
            ).get("change")
            known[statistic, moment] = (
                float(change) if isinstance(change, int | float) else None
            )
        return known[statistic, moment]

    sums: dict[str, dict[str, float | None]] = {}
    for period, (start, end) in bounds.items():
        values: dict[str, float | None] = dict.fromkeys(ids)
        if start < end:
            for slug, statistic in ids.items():
                if (last := sum_before(statistic, end)) is not None:
                    values[slug] = last - (sum_before(statistic, start) or 0.0)
        sums[period] = values
    return sums


class MetricsEngine:
    """The period sums of one controller, read from the recorder."""

    def __init__(
        self,
        coordinator: BoschBuderusDataUpdateCoordinator,
        on_cycle: Callable[[], None],
    ) -> None:
        self._coordinator = coordinator
        self._on_import = on_cycle
        self._hass: HomeAssistant = coordinator.hass
        self._digest: str | None = None
        self._listeners: list[CALLBACK_TYPE] = []
        self._task: asyncio.Task[None] | None = None
        self._again = False
        self._wait_for_commit = False
        self._stopped = False
        self._unsubs: list[CALLBACK_TYPE] = []
        self.history: rrc_energy_statistics.EnergyHistory | None = None
        # By period, None until the first reading.
        self.sums: dict[str, dict[str, float | None]] | None = None
        self.today: date | None = None
        self.first_day: date | None = None
        self.last_day: date | None = None
        self.readings = 0

    @callback
    def start(self) -> None:
        self._unsubs.append(
            async_track_time_change(
                self._hass, self._new_day, hour=0, minute=0, second=30
            )
        )

    @callback
    def stop(self) -> None:
        self._stopped = True
        self.attach(None)
        for unsub in self._unsubs:
            unsub()
        self._unsubs.clear()
        if self._task is not None and not self._task.done():
            self._task.cancel()

    @callback
    def attach(self, history: rrc_energy_statistics.EnergyHistory | None) -> None:
        """Follow the import cycles of ``history`` (a new one after a restart
        of the import replaces the old one)."""
        if self.history is not None and self._on_cycle in self.history.cycle_listeners:
            self.history.cycle_listeners.remove(self._on_cycle)
        self.history = history
        if history is not None:
            history.cycle_listeners.append(self._on_cycle)

    @callback
    def _on_cycle(self) -> None:
        self.request(after_import=True)
        self._on_import()

    @callback
    def _new_day(self, _now: datetime) -> None:
        self.request()

    @callback
    def add_listener(self, listener: CALLBACK_TYPE) -> CALLBACK_TYPE:
        self._listeners.append(listener)

        @callback
        def remove() -> None:
            if listener in self._listeners:
                self._listeners.remove(listener)

        return remove

    @callback
    def request(self, *, after_import: bool = False) -> None:
        """Read the sums again; a request while reading reads once more."""
        if self._stopped:
            return
        self._wait_for_commit |= after_import
        if self._task is not None and not self._task.done():
            self._again = True
            return
        self._task = self._hass.async_create_background_task(
            self._run(), "bosch_buderus_heating_rrc_energy_metrics"
        )

    async def _run(self) -> None:
        self._again = True
        while self._again and not self._stopped:
            self._again = False
            await self._refresh()

    async def _refresh(self) -> None:
        if "recorder" not in self._hass.config.components:
            return
        from homeassistant.helpers.recorder import get_instance

        try:
            instance = get_instance(self._hass)
            if self._wait_for_commit:
                # The rows of the cycle are queued; read once they are stored.
                self._wait_for_commit = False
                try:
                    async with asyncio.timeout(_COMMIT_WAIT):
                        await instance.async_block_till_done()
                except TimeoutError:
                    _LOGGER.debug("The recorder is busy; reading the sums anyway")
            if self._digest is None:
                self._digest = await rrc_energy_statistics.async_gateway_digest(
                    self._hass, self._coordinator.gateway.gateway_id
                )
            zone = dt_util.get_default_time_zone()
            today = dt_util.now().date()
            bounds: dict[str, tuple[datetime, datetime]] = {}
            for period in PERIODS:
                first, end = period_bounds(period, today)
                bounds[period] = (
                    rrc_energy_statistics.day_start(first, zone),
                    rrc_energy_statistics.day_start(end, zone),
                )
            ids = {
                slug: rrc_energy_statistics.statistic_id(self._digest, slug)
                for slug in SLUGS
            }
            sums = await instance.async_add_executor_job(
                _read_sums, self._hass, ids, bounds
            )
        except Exception as err:
            log_failure(
                _LOGGER,
                logging.WARNING,
                "The calculated energy values could not be read",
                error=err,
            )
            return
        state = self.history.state if self.history is not None else None
        self.first_day = state.first_day if state is not None else None
        self.last_day = state.last_day if state is not None else None
        self.sums = sums
        self.today = today
        self.readings += 1
        for listener in tuple(self._listeners):
            listener()


# ------------------------------------------------------------------- names
def _period_template(language: str, period: str) -> str:
    if period == "current_month":
        return localize(
            language,
            "{name} aktueller Monat (berechnet)",
            "{name} this month (calculated)",
        )
    if period == "previous_month":
        return localize(
            language,
            "{name} Vormonat (berechnet)",
            "{name} previous month (calculated)",
        )
    if period == "current_year":
        return localize(
            language,
            "{name} aktuelles Jahr (berechnet)",
            "{name} this year (calculated)",
        )
    return localize(
        language, "{name} Vorjahr (berechnet)", "{name} previous year (calculated)"
    )


def _category_name(language: str, category: str | None) -> str:
    if category == "heating":
        return localize(language, "Heizung", "Heating")
    if category == "hot_water":
        return localize(language, "Warmwasser", "Hot water")
    if category == "cooling":
        return localize(language, "Kühlung", "Cooling")
    return localize(language, "Gesamt", "Total")


def metric_name(language: str, metric: MetricKey, period: str) -> str:
    """A name such as "Total - COP this month (calculated)" (with an en dash)."""
    if metric.kind == "heat_split":
        name = localize(
            language, "Wärmepumpenanteil an der Wärme", "Heat pump share of heat"
        )
    else:
        kind = (
            localize(language, "Leistungszahl", "COP")
            if metric.kind == "cop"
            else localize(language, "Kesselwirkungsgrad", "Boiler efficiency")
        )
        name = f"{_category_name(language, metric.category)} \N{EN DASH} {kind}"
    return _period_template(language, period).format(name=name)


# ---------------------------------------------------------------- entities
_ATTRIBUTES: Final = frozenset(
    {
        "period_start",
        "period_end",
        "days",
        "missing_days",
        "unit_basis",
        "heat_kwh",
        "electricity_kwh",
        "electric_heater_kwh",
        "environmental_energy_kwh",
        "fuel_kwh",
        "auxiliary_electricity_kwh",
        "auxiliary_electricity_included",
        "boiler_kwh",
        "heat_pump_electricity_kwh",
        "environmental_kwh",
        "solar_kwh",
        "boiler_percent",
        "heat_pump_electricity_percent",
        "environmental_percent",
        "solar_percent",
        "reason",
        "derived_from",
    }
)


class RrcEnergyMetricSensor(SensorEntity):
    """One calculated value of one period."""

    _attr_has_entity_name = True
    _attr_should_poll = False
    _attr_state_class = SensorStateClass.MEASUREMENT
    _unrecorded_attributes = _ATTRIBUTES

    def __init__(
        self,
        coordinator: BoschBuderusDataUpdateCoordinator,
        engine: MetricsEngine,
        metric: MetricKey,
        period: str,
    ) -> None:
        self._coordinator = coordinator
        self._engine = engine
        self._metric = metric
        self._period = period
        self._attr_unique_id = metric_unique_id(
            coordinator.gateway.gateway_id, metric, period
        )
        self._attr_translation_key = f"rrc_energy_{metric.kind}"
        self._attr_name = metric_name(coordinator.hass.config.language, metric, period)
        self._attr_entity_registry_enabled_default = metric.enabled_by_default
        if metric.kind == "cop":
            self._attr_suggested_display_precision = 2
        else:
            self._attr_native_unit_of_measurement = PERCENTAGE
            self._attr_suggested_display_precision = 0

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self.async_on_remove(self._engine.add_listener(self.async_write_ha_state))

    @property
    def device_info(self) -> DeviceInfo:
        return device_info_for_resource(self._coordinator, PATH)

    def _values(self) -> tuple[float | None, dict[str, object]] | None:
        engine = self._engine
        if engine.sums is None or engine.today is None:
            return None
        return metric_values(self._metric, engine.sums[self._period])

    @property
    def native_value(self) -> float | None:
        values = self._values()
        return values[0] if values is not None else None

    @property
    def extra_state_attributes(self) -> dict[str, object]:
        engine = self._engine
        values = self._values()
        if values is None or engine.today is None:
            return {"reason": HISTORY_LOADING}
        return {
            **period_attributes(
                self._period, engine.today, engine.first_day, engine.last_day
            ),
            **values[1],
        }


def metric_unique_id(gateway_id: str, metric: MetricKey, period: str) -> str:
    """``<gateway>:energy:history:rrc_energy_<kind>[_<category>]_<period>``."""
    return f"{gateway_id}:{_KEY}:{metric.role}_{period}"


def engine_of(coordinator: BoschBuderusDataUpdateCoordinator) -> MetricsEngine | None:
    return _ENGINES.get(coordinator)


# ----------------------------------------------------------------- tracker
def _track_sensors(
    entry: DiscoveryLifecycle,
    coordinator: BoschBuderusDataUpdateCoordinator,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add the calculated values of a controller as their history values
    appear: checked on every coordinator update and after every import
    cycle."""
    added: set[tuple[MetricKey, str]] = set()
    engine: MetricsEngine | None = None

    @callback
    def discover() -> None:
        nonlocal engine
        if not context_of(coordinator).rrc_plant:
            return  # S11: never on another gateway
        history = rrc_energy_statistics.history_of(coordinator)
        if history is None:
            return
        if engine is None:
            engine = MetricsEngine(coordinator, discover)
            _ENGINES[coordinator] = engine
            engine.start()
            entry.async_on_unload(engine.stop)
        if engine.history is not history:
            engine.attach(history)
        new = [
            (metric, period)
            for metric in available_metrics(history.state.active)
            for period in PERIODS
            if (metric, period) not in added
        ]
        if not new:
            return
        added.update(new)
        async_add_entities(
            [
                RrcEnergyMetricSensor(coordinator, engine, metric, period)
                for metric, period in new
            ]
        )
        engine.request()

    discover()
    entry.async_on_unload(coordinator.async_add_listener(discover))


TRACKERS: Final[Mapping[Platform, Tracker]] = {Platform.SENSOR: _track_sensors}
