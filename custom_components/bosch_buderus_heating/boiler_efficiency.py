"""P14.4: the calculated boiler efficiency of K30/K40 boilers per period.

(heat + solar heat) / (fuel + the boiler's auxiliary electricity) x 100, at
most 150 %: a higher result shows 150 %. The formula is the shared one of
``rrc_energy_metrics`` with the family of the heat source counters
(``HEAT_SOURCE_COUNTERS``). The heat is the energy collection's
``outputProduced``, the fuel its ``burner``, the auxiliary electricity its
``electricity`` and the solar heat the plant's own solar value (the total
only, and only where the plant reports it: never guessed; without it the
efficiency is that of the boiler alone). The attribute
``efficiency_without_solar_percent`` shows the efficiency without the solar
heat as well.

The periods are those of the performance factors: since commissioning from
the collection's counters, today from the counters since midnight, the other
periods from the plant's recordings and the counters' statistics
(``performance_history.boiler_value``). Less than 0.1 kWh of fuel gives no
value (``too_little_fuel``). The collections of a hybrid system also count
the heat pump's heat: such a plant gets no boiler efficiency, and an existing
one shows no value (``hybrid_system``). Expected, untested on a real boiler.
"""

from __future__ import annotations

from datetime import timedelta
from typing import TYPE_CHECKING, Final

from homeassistant.components.sensor import SensorEntity, SensorStateClass
from homeassistant.const import PERCENTAGE
from homeassistant.core import callback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .burner_share import BURNER_PART, hybrid_detected
from .derived_inputs import energy_part, read, resource_energy_part
from .device import device_info_for_resource, grouped_entity_name
from .held_readings import cloud_usable
from .i18n import localize
from .performance import COLLECTIONS, MODES, PRODUCED, heat_pump_root
from .performance_history import (
    AUXILIARY,
    BOILER_HEAT,
    BOILER_ITEMS,
    BOILER_PARTS,
    BOILER_RECORDING_KEYS,
    COUNTERS,
    FUEL,
    SOLAR,
    BoilerPeriodResult,
    PerformanceHistory,
    Period,
)
from .performance_sensors import ENABLED_FACTORS, _mode_name, _template
from .rrc_energy_metrics import (
    HEAT_SOURCE_COUNTERS,
    HISTORY_LOADING,
    IMPLAUSIBLE,
    NO_DATA,
    boiler_efficiency,
)

if TYPE_CHECKING:
    from homeassistant.helpers.device_registry import DeviceInfo

    from .coordinator import BoschBuderusDataUpdateCoordinator

KEY: Final = "calculated_boiler_efficiency"
HYBRID_SYSTEM: Final = "hybrid_system"
_COMPRESSOR: Final = "compressor"


def _key(path: str) -> str:
    return path.strip("/").replace("/", ":")


def _quantities(mode: str) -> tuple[str, ...]:
    return tuple(quantity for item, quantity in BOILER_ITEMS if item == mode)


def efficiency_possible(
    coordinator: BoschBuderusDataUpdateCoordinator, mode: str
) -> bool:
    """The mode's collection reports burner energy above zero and the heat."""
    resources = getattr(coordinator, "resources", None) or {}
    resource = resources.get(COLLECTIONS[mode])
    if resource is None:
        return False
    burner = resource_energy_part(resource, BURNER_PART)
    return (
        burner is not None
        and burner > 0
        and resource_energy_part(resource, PRODUCED) is not None
    )


def hybrid_system(coordinator: BoschBuderusDataUpdateCoordinator) -> bool:
    """A hybrid system: a hybrid manager or system type is reported, the
    plant kind is hybrid, a heat source reports a heat pump's own counters,
    or the gateway's collection counts a compressor. Its collections count
    the heat pump's heat as well. Worked out once per update pass."""
    from .local_selection import LocalSelection

    selection = getattr(coordinator, "local_selection", None)
    if isinstance(selection, LocalSelection):
        return selection._cached(
            ("boiler_hybrid", id(coordinator)), lambda: _hybrid(coordinator)
        )
    return _hybrid(coordinator)


def _hybrid(coordinator: BoschBuderusDataUpdateCoordinator) -> bool:
    if hybrid_detected(coordinator):
        return True
    from .plant_inputs import current_plant

    try:
        plant = current_plant(coordinator)
    except Exception:  # without a plant kind, the readings decide
        plant = None
    if plant is not None and plant.hybrid:
        return True
    if heat_pump_root(coordinator, current=False) is not None:
        return True
    resources = getattr(coordinator, "resources", None) or {}
    resource = resources.get(COLLECTIONS["total"])
    compressor = (
        resource_energy_part(resource, _COMPRESSOR) if resource is not None else None
    )
    return compressor is not None and compressor > 0


def efficiency_modes(
    coordinator: BoschBuderusDataUpdateCoordinator,
) -> tuple[str, ...]:
    """The modes with a boiler efficiency; none on a hybrid system."""
    found = tuple(mode for mode in MODES if efficiency_possible(coordinator, mode))
    if not found or hybrid_system(coordinator):
        return ()
    return found


def efficiency_name(language: str, period: Period, mode: str) -> str:
    kind = localize(language, "Kesselwirkungsgrad", "Boiler efficiency")
    return _template(language, period).format(
        name=f"{_mode_name(language, mode)} \N{EN DASH} {kind}"
    )


def _recording_path(mode: str, quantity: str) -> str:
    from .recordings.series import BY_KEY

    key = BOILER_RECORDING_KEYS[(mode, quantity)]
    series = BY_KEY.get(key)
    if series is not None:
        return series.path
    return f"/recordings/heatSources/emon/{mode}/{BOILER_PARTS[quantity]}"


def _kwh(value: float | None) -> float | None:
    return round(value, 3) if value is not None else None


def efficiency_values(
    amounts: dict[str, float],
) -> tuple[float | None, dict[str, object]]:
    """The efficiency of a boiler's quantities and its attributes."""
    heat = amounts.get(BOILER_HEAT)
    fuel = amounts.get(FUEL)
    auxiliary = amounts.get(AUXILIARY)
    solar = amounts.get(SOLAR)
    attributes: dict[str, object] = {
        "heat_kwh": _kwh(heat),
        "fuel_kwh": _kwh(fuel),
        "auxiliary_electricity_kwh": _kwh(auxiliary),
        "auxiliary_electricity_included": auxiliary is not None,
    }
    if solar is not None:
        attributes["solar_kwh"] = _kwh(solar)
    if heat is None:
        attributes["reason"] = NO_DATA
        return None, attributes
    if heat < 0 or (solar is not None and solar < 0):
        attributes["reason"] = IMPLAUSIBLE
        return None, attributes
    result = boiler_efficiency(
        heat, fuel, auxiliary, solar, family=HEAT_SOURCE_COUNTERS
    )
    if result.value is None:
        attributes["reason"] = result.reason
        return None, attributes
    without = boiler_efficiency(
        heat, fuel, auxiliary, None, family=HEAT_SOURCE_COUNTERS
    )
    attributes["efficiency_without_solar_percent"] = without.value
    return result.value, attributes


class BoilerEfficiencySensor(
    CoordinatorEntity["BoschBuderusDataUpdateCoordinator"], SensorEntity
):
    """A boiler's efficiency of one period and mode (calculated)."""

    _attr_has_entity_name = True
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_native_unit_of_measurement = PERCENTAGE
    _attr_suggested_display_precision = 0
    _attr_translation_key = KEY
    _unrecorded_attributes = frozenset(
        {
            "period_start",
            "period_end",
            "days",
            "missing_days",
            "first_day",
            "heat_kwh",
            "fuel_kwh",
            "auxiliary_electricity_kwh",
            "auxiliary_electricity_included",
            "solar_kwh",
            "efficiency_without_solar_percent",
            "derived_from",
            "reason",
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
        self._attr_unique_id = (
            f"{coordinator.gateway.gateway_id}:{_key(self.resource_path)}"
            f":{KEY}_{period.value}"
        )
        self._attr_name = grouped_entity_name(
            coordinator,
            self.resource_path,
            efficiency_name(coordinator.hass.config.language, period, mode),
        )
        self._attr_entity_registry_enabled_default = (period, mode) in ENABLED_FACTORS
        self._value: float | None = None
        self._attributes: dict[str, object] = {"reason": HISTORY_LOADING}

    @property
    def available(self) -> bool:
        # Over a short cloud blip the value stays shown; X11 (H-B3-2b): after
        # that too while its collection is current (read locally).
        return (
            cloud_usable(self.coordinator)
            or read(self.coordinator, self.resource_path) is not None
        )

    @property
    def device_info(self) -> DeviceInfo:
        return device_info_for_resource(self.coordinator, self.resource_path)

    @property
    def native_value(self) -> float | None:
        return self._value

    @property
    def extra_state_attributes(self) -> dict[str, object]:
        return self._attributes

    def _derive(self) -> tuple[float | None, dict[str, object]]:
        if hybrid_system(self.coordinator):
            return None, {"reason": HYBRID_SYSTEM}
        if self._period is Period.SINCE_COMMISSIONING:
            return self._lifetime()
        result = self._engine.boiler_value(self._period, self._mode)
        if result is None:
            if self._period is not Period.TODAY and not self._engine.history_read:
                return None, {"reason": HISTORY_LOADING}
            return None, {"reason": NO_DATA}
        value, attributes = efficiency_values(result.amounts)
        return value, {
            **self._period_attributes(result),
            **attributes,
            "derived_from": self._derived_from(result),
        }

    def _lifetime(self) -> tuple[float | None, dict[str, object]]:
        """Since commissioning: the collection's counters as they are now."""
        reading = read(self.coordinator, self.resource_path)
        if reading is None:
            return None, {"reason": NO_DATA}
        amounts = {
            quantity: value
            for quantity in _quantities(self._mode)
            if (value := energy_part(reading, BOILER_PARTS[quantity])) is not None
        }
        if BOILER_HEAT not in amounts or FUEL not in amounts:
            return None, {"reason": NO_DATA}
        value, attributes = efficiency_values(amounts)
        return value, {
            **attributes,
            "derived_from": {self.resource_path: reading.origin},
        }

    @staticmethod
    def _period_attributes(result: BoilerPeriodResult) -> dict[str, object]:
        attributes: dict[str, object] = {
            "period_start": result.start.isoformat(),
            "period_end": (result.end - timedelta(days=1)).isoformat(),
            "days": result.days,
            "missing_days": result.missing_days,
        }
        if result.first_day is not None:
            attributes["first_day"] = result.first_day.isoformat()
        return attributes

    def _derived_from(self, result: BoilerPeriodResult) -> dict[str, str]:
        found: dict[str, str] = {}
        for quantity, sources in result.sources.items():
            if COUNTERS in sources:
                reading = read(self.coordinator, self.resource_path)
                found[self.resource_path] = (
                    reading.origin if reading is not None else COUNTERS
                )
            if sources - {COUNTERS}:
                found[_recording_path(self._mode, quantity)] = "recording"
        return dict(sorted(found.items()))

    def _refresh(self) -> None:
        self._sync_once()
        self._value, self._attributes = self._derive()

    def _sync_once(self) -> None:
        """Take the counters' readings once per update pass (shared with the
        performance factors of the gateway)."""
        from .local_selection import LocalSelection

        selection = getattr(self.coordinator, "local_selection", None)
        if isinstance(selection, LocalSelection):
            selection._cached(("performance_sync", id(self._engine)), self._engine.sync)
        else:
            self._engine.sync()

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self._engine.track_boiler()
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
