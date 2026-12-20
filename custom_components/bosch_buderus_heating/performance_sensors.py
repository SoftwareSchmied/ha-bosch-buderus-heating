"""Calculated performance sensors: current COP, performance factors, spreads.

Each one is named "(calculated)" and lists its inputs in ``derived_from``.
None of them sends a request of its own: they combine readings the
integration reads anyway, the plant's recordings and the counters'
long-term statistics (``performance``, ``performance_history``).

Enabled by default: the current COP, the performance factor of today, of
this year and since commissioning (in total) and the primary circuit
spread. The other periods, the per-mode factors and the brine spread are
disabled by default; the history behind them is kept all the same, so an
enabled entity shows its value at once. K30/K40 boilers get their calculated
efficiency per period as well (``boiler_efficiency``).
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Collection
from datetime import timedelta
from functools import partial
from typing import TYPE_CHECKING, Any, Final

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorStateClass,
)
from homeassistant.const import UnitOfTemperature
from homeassistant.core import callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.entity import Entity
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .auxiliary_heater_note import auxiliary_heater_note
from .burner_share import BURNER_PART, BURNER_SHARE, burner_share
from .const import DOMAIN
from .cop_plausibility import LowCopWatch
from .cop_start import StartPhase
from .derived_inputs import read, resource_energy_part
from .device import device_info_for_resource, grouped_entity_name
from .entity_keys import semantic_key
from .held_readings import cloud_usable
from .i18n import localize
from .performance import (
    COLLECTIONS,
    COMPRESSOR_POWER,
    HEAT_OUTPUT,
    HEAT_PUMP_COUNTERS,
    HP_PREFIX,
    INLET,
    MODES,
    OUTLET,
    RETURN,
    LiveResult,
    brine_input_paths,
    brine_roots,
    brine_spread,
    cop_input_paths,
    cop_possible,
    counter_possible,
    heat_pump_counter_possible,
    heat_pump_lifetime,
    lifetime,
    live_cop,
    primary_spread,
    spread_input_paths,
    spread_possible,
    spread_supply,
    unknown_reason,
)
from .performance_history import (
    COUNTERS,
    HEAT_PUMP_RECORDINGS,
    HEAT_PUMP_RECORDINGS_ONLY,
    PerformanceHistory,
    Period,
    PeriodResult,
    engine_for,
    source_text,
)
from .performance_note import little_heat_attributes
from .plant_inputs import current_plant, plant_settled, previous_plant
from .recordings.gating import heat_pump_source_basis
from .update_gate import follow_clock
from .writes import context_of

if TYPE_CHECKING:
    from homeassistant.helpers.device_registry import DeviceInfo
    from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

    from .coordinator import BoschBuderusDataUpdateCoordinator
    from .platform_scope import DiscoveryLifecycle

_LOGGER = logging.getLogger(__name__)

HEAT_SOURCES: Final = "/heatSources"
ENABLED_FACTORS: Final = frozenset(
    {
        (Period.TODAY, "total"),
        (Period.YESTERDAY, "total"),
        (Period.CURRENT_MONTH, "total"),
        (Period.PREVIOUS_MONTH, "total"),
        (Period.CURRENT_YEAR, "total"),
        (Period.PREVIOUS_YEAR, "total"),
        (Period.SINCE_COMMISSIONING, "total"),
    }
)
HISTORY_LOADING: Final = "history_loading"
_RECORDING: Final = "/recordings/heatSources/emon/{mode}/{kind}"
_HEAT_SOURCE_RECORDING: Final = "/recordings/heatSources/{source}/emon/{mode}/{kind}"
# A hybrid system's heat pump without recordings of its own: a month or a year
# from the counters alone stays unknown while they cover less than this share
# of the period's days so far.
PARTIAL_PERIOD: Final = "partial_period"
MIN_COVERAGE_PERCENT: Final = 50.0
_LONG_PERIODS: Final = frozenset(
    {
        Period.CURRENT_MONTH,
        Period.PREVIOUS_MONTH,
        Period.CURRENT_YEAR,
        Period.PREVIOUS_YEAR,
    }
)


def _key(path: str) -> str:
    return semantic_key(path, None)


def factor_unique_id(gateway_id: str, mode: str, period: Period) -> str:
    """The unique ID of the performance factor of a mode and period."""
    return (
        f"{gateway_id}:{_key(COLLECTIONS[mode])}"
        f":calculated_performance_factor_{period.value}"
    )


def sync_once(
    coordinator: BoschBuderusDataUpdateCoordinator, engine: PerformanceHistory
) -> None:
    """Take the counters' readings once per update pass: all calculated
    sensors of a gateway that share one engine (performance factors, boiler
    efficiency), and the readings cannot change while a synchronous pass
    runs."""
    from .local_selection import LocalSelection

    selection = getattr(coordinator, "local_selection", None)
    if isinstance(selection, LocalSelection):
        selection._cached(("performance_sync", id(engine)), engine.sync)
    else:
        engine.sync()


class _LiveSensor(CoordinatorEntity["BoschBuderusDataUpdateCoordinator"], SensorEntity):
    """A live calculated value; ``_derive`` works it out."""

    _attr_has_entity_name = True
    _attr_state_class = SensorStateClass.MEASUREMENT

    def __init__(
        self,
        coordinator: BoschBuderusDataUpdateCoordinator,
        path: str,
        key: str,
        name: str,
        inputs: tuple[str, ...],
    ) -> None:
        super().__init__(coordinator)
        self.resource_path = path
        self.extra_resource_paths = inputs
        self._attr_translation_key = key
        self._attr_unique_id = f"{coordinator.gateway.gateway_id}:{_key(path)}:{key}"
        self._attr_name = grouped_entity_name(coordinator, path, name)
        self._result = LiveResult(None)

    @property
    def available(self) -> bool:
        # H-B3-2: over a short cloud blip the value stays shown; X11
        # (H-B3-2b): after that too while its own inputs are current (read
        # locally), like the defrost and activity values.
        return cloud_usable(self.coordinator) or self._inputs_current()

    def _required_inputs(self) -> tuple[tuple[str, ...], ...]:
        """Groups of paths; each group needs one current reading."""
        return ()

    def _inputs_current(self) -> bool:
        groups = self._required_inputs()
        return bool(groups) and all(
            any(read(self.coordinator, path) is not None for path in group)
            for group in groups
        )

    @property
    def device_info(self) -> DeviceInfo:
        return device_info_for_resource(self.coordinator, self.resource_path)

    @property
    def native_value(self) -> float | None:
        return self._result.value

    @property
    def extra_state_attributes(self) -> dict[str, object]:
        return self._result.attributes

    def _derive(self) -> LiveResult:
        raise NotImplementedError

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self._result = self._derive()

    @callback
    def _handle_coordinator_update(self) -> None:
        self._result = self._derive()
        super()._handle_coordinator_update()

    async def async_update(self) -> None:
        """Calculated from readings the integration reads anyway."""


class CurrentCopSensor(_LiveSensor):
    """Heat output over electrical power while the compressor runs."""

    _attr_suggested_display_precision = 2
    _unrecorded_attributes = frozenset(
        {
            "heat_output_kw",
            "compressor_power_kw",
            "heater_power_kw",
            "electrical_power_kw",
            "side",
            "brine_pump_included",
            "derived_from",
        }
    )

    def __init__(self, coordinator: BoschBuderusDataUpdateCoordinator) -> None:
        self._phase = StartPhase()
        self._low = LowCopWatch()
        super().__init__(
            coordinator,
            HEAT_SOURCES,
            "calculated_cop",
            localize(
                coordinator.hass.config.language,
                "Aktuelle Leistungszahl (berechnet)",
                "Current COP (calculated)",
            ),
            cop_input_paths(coordinator),
        )

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        # X120: the start phase and the low-COP time end with the clock,
        # without new readings.
        self.async_on_remove(
            follow_clock(self.coordinator, self._handle_coordinator_update)
        )

    def _required_inputs(self) -> tuple[tuple[str, ...], ...]:
        return ((HEAT_OUTPUT,), COMPRESSOR_POWER)

    def _derive(self) -> LiveResult:
        return live_cop(self.coordinator, self._phase, self._low)


class PrimarySpreadSensor(_LiveSensor):
    """Supply (TC3, else TC1) minus return (TC0) of the heat pump."""

    _attr_device_class = SensorDeviceClass.TEMPERATURE_DELTA
    _attr_native_unit_of_measurement = UnitOfTemperature.KELVIN
    _attr_suggested_display_precision = 1
    _unrecorded_attributes = frozenset(
        {
            "supply_temperature",
            "return_temperature",
            "primary_flow",
            "circuit_flow",
            "derived_from",
        }
    )

    def __init__(self, coordinator: BoschBuderusDataUpdateCoordinator) -> None:
        super().__init__(
            coordinator,
            HEAT_SOURCES,
            "calculated_primary_spread",
            localize(
                coordinator.hass.config.language,
                "Spreizung Primärkreis (berechnet)",
                "Primary circuit spread (calculated)",
            ),
            spread_input_paths(coordinator),
        )

    def _required_inputs(self) -> tuple[tuple[str, ...], ...]:
        return (RETURN,)

    def _inputs_current(self) -> bool:
        # The supply counts as the value counts it (TC3 where the plant has it).
        return (
            super()._inputs_current() and spread_supply(self.coordinator)[0] is not None
        )

    def _derive(self) -> LiveResult:
        return primary_spread(self.coordinator)


class BrineSpreadSensor(_LiveSensor):
    """Brine inlet minus brine outlet."""

    _attr_device_class = SensorDeviceClass.TEMPERATURE_DELTA
    _attr_native_unit_of_measurement = UnitOfTemperature.KELVIN
    _attr_suggested_display_precision = 1
    _attr_entity_registry_enabled_default = False
    _unrecorded_attributes = frozenset(
        {"inlet_temperature", "outlet_temperature", "derived_from"}
    )

    def __init__(
        self, coordinator: BoschBuderusDataUpdateCoordinator, root: str
    ) -> None:
        self._root = root
        super().__init__(
            coordinator,
            root + "/brineCircuit",
            "calculated_brine_spread",
            localize(
                coordinator.hass.config.language,
                "Spreizung Sole (berechnet)",
                "Brine spread (calculated)",
            ),
            brine_input_paths(coordinator, root),
        )

    def _required_inputs(self) -> tuple[tuple[str, ...], ...]:
        return ((self._root + INLET,), (self._root + OUTLET,))

    def _derive(self) -> LiveResult:
        return brine_spread(self.coordinator, self._root)


# ------------------------------------------------------------- factors
def _mode_name(language: str, mode: str) -> str:
    if mode == "ch":
        return localize(language, "Heizung", "Heating")
    if mode == "dhw":
        return localize(language, "Warmwasser", "Hot water")
    return localize(language, "Gesamt", "Total")


def _template(language: str, period: Period) -> str:
    if period is Period.TODAY:
        return localize(
            language, "{name} heute (berechnet)", "{name} today (calculated)"
        )
    if period is Period.YESTERDAY:
        return localize(
            language, "{name} gestern (berechnet)", "{name} yesterday (calculated)"
        )
    if period is Period.CURRENT_MONTH:
        return localize(
            language,
            "{name} aktueller Monat (berechnet)",
            "{name} this month (calculated)",
        )
    if period is Period.PREVIOUS_MONTH:
        return localize(
            language,
            "{name} Vormonat (berechnet)",
            "{name} previous month (calculated)",
        )
    if period is Period.CURRENT_YEAR:
        return localize(
            language,
            "{name} aktuelles Jahr (berechnet)",
            "{name} this year (calculated)",
        )
    if period is Period.PREVIOUS_YEAR:
        return localize(
            language, "{name} Vorjahr (berechnet)", "{name} previous year (calculated)"
        )
    return localize(
        language,
        "{name} seit Inbetriebnahme (berechnet)",
        "{name} since commissioning (calculated)",
    )


def factor_name(language: str, period: Period, mode: str) -> str:
    kind = localize(language, "Arbeitszahl", "Performance factor")
    return _template(language, period).format(
        name=f"{_mode_name(language, mode)} \N{EN DASH} {kind}"
    )


class PerformanceFactorSensor(
    CoordinatorEntity["BoschBuderusDataUpdateCoordinator"], SensorEntity
):
    """Heat over electricity of one period and mode."""

    _attr_has_entity_name = True
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_suggested_display_precision = 2
    _attr_translation_key = "calculated_performance_factor"
    _unrecorded_attributes = frozenset(
        {
            "period_start",
            "period_end",
            "heat_kwh",
            "electricity_kwh",
            "heat_source",
            "electricity_source",
            "days",
            "missing_days",
            "defrost_not_netted_days",
            "first_day",
            "derived_from",
            "reason",
            "note",
            "little_heat_below_kwh",
            "basis",
            "coverage_percent",
            "environmental_energy_kwh",
        }
    )

    def __init__(
        self,
        coordinator: BoschBuderusDataUpdateCoordinator,
        engine: PerformanceHistory,
        period: Period,
        mode: str,
    ) -> None:
        super().__init__(coordinator)
        self._engine = engine
        self._period = period
        self._mode = mode
        self.resource_path = COLLECTIONS[mode]
        self._attr_unique_id = factor_unique_id(
            coordinator.gateway.gateway_id, mode, period
        )
        self._attr_name = grouped_entity_name(
            coordinator,
            self.resource_path,
            factor_name(coordinator.hass.config.language, period, mode),
        )
        self._attr_entity_registry_enabled_default = (period, mode) in ENABLED_FACTORS
        self._result: PeriodResult | None = None
        # The path of the heat pump's own counters (or its heat source, for
        # its own recordings) while they are the basis, and which basis.
        self._heat_pump_path: str | None = None
        self._basis: str | None = None

    @property
    def available(self) -> bool:
        # H-B3-2: over a short cloud blip the value stays shown; X11
        # (H-B3-2b): after that too while the counters of its mode are
        # current (read locally).
        return (
            cloud_usable(self.coordinator)
            or lifetime(self.coordinator, self._engine_mode) is not None
        )

    @property
    def device_info(self) -> DeviceInfo:
        return device_info_for_resource(self.coordinator, self.resource_path)

    @property
    def native_value(self) -> float | None:
        if self._heat_pump_path is None and self._burner_share():
            return None
        if self._partial():
            return None
        return self._result.ratio if self._result is not None else None

    def _coverage(self) -> float | None:
        """For the heat pump of a hybrid system: the share of the period's days
        so far (up to today) that have a value, in percent."""
        result = self._result
        if self._heat_pump_path is None or result is None or result.start is None:
            return None
        end = result.end or result.start
        elapsed = (
            min(end, self._engine.today() + timedelta(days=1)) - result.start
        ).days
        if elapsed <= 0:
            return None
        return min(100.0, round(100.0 * result.days / elapsed, 1))

    def _partial(self) -> bool:
        """A month or a year of a hybrid system's heat pump from its counters
        alone (no recording of its own for the heat or the electricity) that
        covers less than ``MIN_COVERAGE_PERCENT`` of the period so far."""
        result = self._result
        if self._period not in _LONG_PERIODS or result is None:
            return False
        if result.heat_sources - {COUNTERS} and result.electricity_sources - {COUNTERS}:
            return False
        coverage = self._coverage()
        return coverage is not None and coverage < MIN_COVERAGE_PERCENT

    def _burner_share(self) -> bool:
        """Heat of a burner is not covered by the heat pump's electricity."""
        return burner_share(self.coordinator, self.resource_path)

    def _heat_pump_basis(self) -> tuple[str, str] | None:
        """The basis of the heat pump's own values when the gateway's heat
        includes a boiler's: its own counters (their path), else (P15.1) its
        own recordings of heat and compressor (its heat source's path), for a
        hybrid system whose heat pump reports no counters."""
        if not self._burner_share():
            return None
        found = heat_pump_lifetime(self.coordinator, self._mode)
        if found is not None:
            return found[1], HEAT_PUMP_COUNTERS
        source = self._engine.heat_pump_recordings(self._mode)
        if source is not None:
            return f"/heatSources/{source}", HEAT_PUMP_RECORDINGS
        return None

    @property
    def extra_state_attributes(self) -> dict[str, object] | None:
        attributes = self._period_attributes()
        # A cascade whose auxiliary heater is not in these values says so.
        note = auxiliary_heater_note(self.coordinator)
        return {**(attributes or {}), **note} if note else attributes

    def _period_attributes(self) -> dict[str, object] | None:
        result = self._result
        basis = self._heat_pump_path is not None
        if result is None:
            if basis:
                if self._period not in (Period.TODAY, Period.SINCE_COMMISSIONING) and (
                    not self._engine.history_read
                ):
                    return {"basis": self._basis, "reason": HISTORY_LOADING}
                if self._basis == HEAT_PUMP_RECORDINGS:
                    # No counters: no value since commissioning, today only
                    # from the hours recorded so far.
                    return {"basis": self._basis, "reason": HEAT_PUMP_RECORDINGS_ONLY}
                return {"basis": self._basis}
            if self._burner_share():
                return {"reason": BURNER_SHARE}
            if self._period not in (Period.TODAY, Period.SINCE_COMMISSIONING) and (
                not self._engine.history_read
            ):
                return {"reason": HISTORY_LOADING}
            return None
        attributes: dict[str, object] = {}
        if result.start is not None and result.end is not None:
            attributes["period_start"] = result.start.isoformat()
            attributes["period_end"] = result.end.fromordinal(
                result.end.toordinal() - 1
            ).isoformat()
        attributes.update(
            {
                "heat_kwh": round(result.heat, 3),
                "electricity_kwh": round(result.electricity, 3),
                "heat_source": source_text(result.heat_sources),
                "electricity_source": source_text(result.electricity_sources),
            }
        )
        if result.start is not None:
            attributes["days"] = result.days
            attributes["missing_days"] = result.missing_days
        if result.defrost_not_netted_days:
            # P87: a finished month summed from the plant's days, its month
            # value (which nets the defrost) not confirmed (yet).
            attributes["defrost_not_netted_days"] = result.defrost_not_netted_days
        if result.first_day is not None:
            attributes["first_day"] = result.first_day.isoformat()
        attributes["derived_from"] = self._derived_from(result)
        partial = False
        if basis:
            attributes["basis"] = self._basis
            coverage = self._coverage()
            if coverage is not None:
                attributes["coverage_percent"] = coverage
            partial = self._partial()
            environmental = result.heat - result.electricity
            if not partial and environmental >= -1e-9:
                # Heat minus electricity; a negative difference is no value.
                attributes["environmental_energy_kwh"] = round(
                    max(0.0, environmental), 3
                )
        if not basis and self._burner_share():
            attributes["reason"] = BURNER_SHARE
        elif partial:
            attributes["reason"] = PARTIAL_PERIOD
        elif result.ratio is None:
            attributes["reason"] = unknown_reason(result.electricity)
        else:
            attributes.update(little_heat_attributes(self._period, result.heat))
        return attributes

    def _derived_from(self, result: PeriodResult) -> dict[str, str]:
        found: dict[str, str] = {}
        sources = result.heat_sources | result.electricity_sources
        if COUNTERS in sources:
            live = self._engine.live_origin(self._engine_mode)
            found[self._heat_pump_path or self.resource_path] = live or COUNTERS
        if self._heat_pump_path is not None:
            # The heat pump's own recordings under its heat source.
            source = self._heat_pump_path.split("/")[2]
            if result.heat_sources - {COUNTERS}:
                found[
                    _HEAT_SOURCE_RECORDING.format(
                        source=source, mode=self._mode, kind="outputProduced"
                    )
                ] = "recording"
            if result.electricity_sources - {COUNTERS}:
                found[
                    _HEAT_SOURCE_RECORDING.format(
                        source=source, mode=self._mode, kind="compressor"
                    )
                ] = "recording"
            return dict(sorted(found.items()))
        if result.heat_sources - {COUNTERS}:
            found[_RECORDING.format(mode=self._mode, kind="outputProduced")] = (
                "recording"
            )
        if result.electricity_sources - {COUNTERS}:
            for kind in ("compressor", "eheater"):
                found[_RECORDING.format(mode=self._mode, kind=kind)] = "recording"
        return dict(sorted(found.items()))

    @property
    def _engine_mode(self) -> str:
        return HP_PREFIX + self._mode if self._heat_pump_path else self._mode

    def _refresh(self) -> None:
        self._sync_once()
        found = self._heat_pump_basis()
        self._heat_pump_path, self._basis = found if found is not None else (None, None)
        self._result = self._engine.value(self._period, self._engine_mode)

    def _sync_once(self) -> None:
        sync_once(self.coordinator, self._engine)

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self.async_on_remove(self._engine.add_listener(self._history_updated))
        self._refresh()

    @callback
    def _history_updated(self) -> None:
        self._refresh()
        self.async_write_ha_state()

    @callback
    def _handle_coordinator_update(self) -> None:
        self._refresh()
        super()._handle_coordinator_update()

    async def async_update(self) -> None:
        """Calculated from readings the integration reads anyway."""


# B3 (#155): a boiler alone gets no performance factors. Its collections
# count the burner's fuel and the boiler's auxiliary electricity, so a factor
# of them would never have a value (``burner_share``); the boiler efficiency
# shows that plant's figures (``boiler_efficiency``).
PLANT_BOILER: Final = "boiler"
HEAT_PUMP_COMPONENT_ON_BOILER: Final = "heat_pump_component_on_boiler_plant"


def boiler_alone(coordinator: BoschBuderusDataUpdateCoordinator) -> bool | None:
    """Whether the plant is a boiler without a heat pump.

    ``False`` as soon as anything shows a heat pump: a hybrid system or
    hybrid manager, a heat source's own heat pump counters, a compressor in
    the gateway's collection (``hybrid_system``) or a plant kind other than
    a boiler. ``True`` only for the plant kind ``boiler`` of the plant
    model without any of that; ``None`` while the plant kind is not known
    (before the plant model's stored row is read, when its inputs contradict
    each other, or with a heat pump component at the heat generator's place).
    """
    from .boiler_efficiency import hybrid_system

    kind = _plant_kind(coordinator)
    if kind is not None and kind != PLANT_BOILER:
        return False
    if hybrid_system(coordinator):
        return False
    return True if kind == PLANT_BOILER else None


def _plant_kind(coordinator: BoschBuderusDataUpdateCoordinator) -> str | None:
    """The plant kind of the plant model; ``None`` while not known, and for
    a boiler whose component list shows a heat pump component at the heat
    generator's place (not known either way)."""
    try:
        plant = current_plant(coordinator)
    except Exception:  # without a plant kind it is not known
        return None
    if plant is None or (
        plant.plant_kind == PLANT_BOILER
        and HEAT_PUMP_COMPONENT_ON_BOILER in plant.conflicts
    ):
        return None
    return plant.plant_kind


def boiler_before(coordinator: BoschBuderusDataUpdateCoordinator) -> bool:
    """Whether the plant was a boiler alone in the run before as well (the
    plant model's stored row as read at the start of this run): the plant
    kind ``boiler`` without a heat pump component at the heat generator's
    place. False without a stored row."""
    previous = previous_plant(coordinator)
    return (
        previous is not None
        and previous.plant_kind == PLANT_BOILER
        and HEAT_PUMP_COMPONENT_ON_BOILER not in previous.conflicts
    )


def _gateway_factor(coordinator: BoschBuderusDataUpdateCoordinator, mode: str) -> bool:
    """Whether the gateway's collection of a mode gets performance factors.

    Not on a boiler alone. A collection that reports burner energy above
    zero waits while the plant kind is not known, so that a boiler never
    gets them for the time until its plant kind is known; any heat pump
    found later adds them. A collection without burner energy (a heat
    pump's, also with a burner part of zero) gets them at once, as before.
    """
    kind = _plant_kind(coordinator)
    if kind is not None and kind != PLANT_BOILER:
        return True
    if kind is None:
        resources = getattr(coordinator, "resources", None) or {}
        resource = resources.get(COLLECTIONS[mode])
        if resource is None:
            return True
        burner = resource_energy_part(resource, BURNER_PART)
        if burner is None or burner <= 0:
            return True
    return boiler_alone(coordinator) is False


def _cleanup_due(
    coordinator: BoschBuderusDataUpdateCoordinator, added: Collection[str]
) -> bool:
    """Whether the entries of former performance factors may need removing:
    no factor was added in this run, a collection offers the counters a
    factor would take, and the plant is a boiler alone."""
    if any(key.startswith("factor:") for key in added):
        return False
    if context_of(coordinator).rrc_plant:
        return False
    if not any(counter_possible(coordinator, mode) for mode in MODES):
        return False
    return boiler_alone(coordinator) is True


@callback
def remove_boiler_factors(
    coordinator: BoschBuderusDataUpdateCoordinator, added: Collection[str]
) -> int:
    """B3 (#155): remove the registry entries earlier versions created for
    the performance factors of a boiler alone; they are no longer provided.

    Only once the plant is a boiler alone by current readings and was one
    in the run before as well (``boiler_before``: one run told as a boiler
    by mistake, for a hybrid system, removes nothing), only this
    gateway's factor entries of this integration and config entry, never
    one added in this run, never one of a read-only view, and never one the
    user customised: a name, icon, area, label, a switch-off or hiding of
    their own (the integration's rule for entries it removes) or an entity
    ID set in Home Assistant. Those stay as they are. Returns the number of
    entries removed.
    """
    from homeassistant.helpers.entity_platform import async_get_platforms

    from . import _user_customised
    from .given_entity_ids import entity_id_given

    entry = getattr(coordinator, "config_entry", None)
    if (
        entry is None
        or getattr(coordinator, "read_only_view", False) is True
        or boiler_alone(coordinator) is not True
        or not plant_settled(coordinator)
        or not boiler_before(coordinator)
    ):
        return 0
    hass = coordinator.hass
    registry = er.async_get(hass)
    gateway_id = coordinator.gateway.gateway_id
    running = {
        entity_id
        for platform in async_get_platforms(hass, DOMAIN)
        if platform.domain == "sensor"
        for entity_id in platform.entities
    }
    removed = 0
    for mode in MODES:
        for period in Period:
            if f"factor:{mode}:{period.value}" in added:
                continue
            entity_id = registry.async_get_entity_id(
                "sensor", DOMAIN, factor_unique_id(gateway_id, mode, period)
            )
            found = registry.async_get(entity_id) if entity_id is not None else None
            if (
                found is None
                or found.config_entry_id != entry.entry_id
                or found.entity_id in running
                or _user_customised(found)
                or not entity_id_given(hass, registry, found)
            ):
                continue
            registry.async_remove(found.entity_id)
            removed += 1
    if removed:
        _LOGGER.info(
            "Removed %d performance factor entities of a boiler without a heat "
            "pump; they never had a value there",
            removed,
        )
    return removed


# ------------------------------------------------------------- tracking
type _Factory = Callable[[], Entity]


def _candidates(
    coordinator: BoschBuderusDataUpdateCoordinator,
) -> list[tuple[str, _Factory]]:
    found: list[tuple[str, _Factory]] = []
    if not (getattr(coordinator, "data", None) or {}):
        return found
    if context_of(coordinator).rrc_plant:
        return found
    if cop_possible(coordinator):
        found.append(("cop", partial(CurrentCopSensor, coordinator)))
    if spread_possible(coordinator):
        found.append(("spread", partial(PrimarySpreadSensor, coordinator)))
    found.extend(
        (f"brine:{root}", partial(BrineSpreadSensor, coordinator, root))
        for root in brine_roots(coordinator)
    )
    modes = [
        mode
        for mode in MODES
        if (counter_possible(coordinator, mode) and _gateway_factor(coordinator, mode))
        or (
            heat_pump_counter_possible(coordinator, mode)
            and burner_share(coordinator, COLLECTIONS[mode])
        )
    ]
    # P14.4: a boiler's efficiency (``boiler_efficiency``).
    from .boiler_efficiency import BoilerEfficiencySensor, efficiency_modes

    boiler = efficiency_modes(coordinator)
    engine = (
        engine_for(coordinator)
        if modes or boiler or heat_pump_source_basis(coordinator) == "plant_kind"
        else None
    )
    if engine is not None:
        # P15.1: a hybrid system's heat pump without counters of its own,
        # once its own recordings of the mode have answered.
        modes.extend(
            mode
            for mode in MODES
            if mode not in modes
            and burner_share(coordinator, COLLECTIONS[mode])
            and engine.heat_pump_recordings(mode) is not None
        )
    if modes and engine is not None:
        found.extend(
            (
                f"factor:{mode}:{period.value}",
                partial(PerformanceFactorSensor, coordinator, engine, period, mode),
            )
            for mode in modes
            for period in Period
        )
    if boiler and engine is not None:
        found.extend(
            (
                f"efficiency:{mode}:{period.value}",
                partial(BoilerEfficiencySensor, coordinator, engine, period, mode),
            )
            for mode in boiler
            for period in Period
        )
    return found


def track_performance_sensors(
    entry: DiscoveryLifecycle,
    coordinator: BoschBuderusDataUpdateCoordinator,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add each performance sensor once its inputs exist.

    B3 (#155): on a boiler alone the entries of its former performance
    factors are removed once per run (``remove_boiler_factors``). The
    check ends for the run once the result rests on current readings, or
    when the plant was no boiler alone in the run before: that stays so for
    the whole run (the stored row is read once at its start).
    """
    seen: set[str] = set()
    cleaned = False

    @callback
    def discover() -> None:
        nonlocal cleaned
        additions: list[Any] = []
        for key, create in _candidates(coordinator):
            if key not in seen:
                seen.add(key)
                additions.append(create())
        if additions:
            async_add_entities(additions)
        if not cleaned and _cleanup_due(coordinator, seen):
            try:
                remove_boiler_factors(coordinator, seen)
            except Exception:  # a cleanup never stops the sensors
                _LOGGER.debug("Performance factor entries not removed", exc_info=True)
                cleaned = True
            else:
                cleaned = plant_settled(coordinator) or not boiler_before(coordinator)

    discover()
    entry.async_on_unload(coordinator.async_add_listener(discover))
