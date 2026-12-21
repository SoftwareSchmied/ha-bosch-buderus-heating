"""Sensors of the periods of the plant's recordings.

One sensor per measure, period and method. Its value is the last one the
manager published; today (the solar yield only) is the day still running.
A past period (yesterday, previous month, previous year)
changes only once the new period is final, so for a while after midnight or
the first of a month the attributes ``period_start``/``period_end`` still
name the period before. The values are no counters (no state class): the
hourly values go into the statistics through the optional import.
"""

from __future__ import annotations

from collections.abc import Callable
from functools import partial
from typing import TYPE_CHECKING, Any

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity
from homeassistant.const import (
    UnitOfEnergy,
    UnitOfTemperature,
    UnitOfTime,
    UnitOfVolume,
)
from homeassistant.core import callback
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from ..auxiliary_heater_note import auxiliary_heater_note
from ..burner_share import hybrid_plant
from ..device import device_info_for_resource, grouped_entity_name
from ..platform_scope import DiscoveryLifecycle
from .gating import heat_pump_source, heat_pump_source_basis
from .manager import RecordingsManager, manager_for
from .measures import EntitySpec, boiler_heat, boiler_measure, entity_name
from .series import Quantity

if TYPE_CHECKING:
    from ..coordinator import BoschBuderusDataUpdateCoordinator

_KINDS: dict[Quantity, tuple[SensorDeviceClass | None, str | None, int]] = {
    Quantity.ENERGY: (SensorDeviceClass.ENERGY, UnitOfEnergy.KILO_WATT_HOUR, 2),
    Quantity.DURATION: (SensorDeviceClass.DURATION, UnitOfTime.HOURS, 1),
    Quantity.TEMPERATURE: (SensorDeviceClass.TEMPERATURE, UnitOfTemperature.CELSIUS, 1),
    Quantity.VOLUME: (SensorDeviceClass.WATER, UnitOfVolume.LITERS, 0),
    Quantity.GAS: (SensorDeviceClass.GAS, UnitOfVolume.CUBIC_METERS, 3),
    Quantity.COUNT: (None, None, 0),
}


def unique_id(gateway_id: str, spec: EntitySpec) -> str:
    """``<gateway>:recordings:<path>:<period>[:calculated]``."""
    return f"{gateway_id}:recordings:{spec.key}"


def track_recording_sensors(
    entry: DiscoveryLifecycle,
    coordinator: BoschBuderusDataUpdateCoordinator,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add the period sensors of every series that answered, each once."""
    manager = manager_for(coordinator)
    if manager is None:
        return
    seen: set[str] = set()

    @callback
    def discover() -> None:
        if not manager.loaded:
            return
        additions = []
        for spec in manager.specs():
            if spec.key not in seen:
                seen.add(spec.key)
                additions.append(RecordingPeriodSensor(coordinator, manager, spec))
        if additions:
            async_add_entities(additions)

    discover()
    entry.async_on_unload(manager.add_listener(discover))
    entry.async_on_unload(partial(manager.detach, coordinator))


class RecordingPeriodSensor(SensorEntity):
    _attr_has_entity_name = True
    _attr_should_poll = False
    _unrecorded_attributes = frozenset(
        {
            "period_start",
            "period_end",
            "source",
            "resolution",
            "derived_from",
            "method",
            "counter_history_start",
            "heat_generator",
            "parts_missing",
            "calculated_electric_heater_share_percent",
            "hours_recorded",
            "hours_in_day",
            "hours_with_value",
            "incomplete_days",
        }
    )

    def __init__(
        self,
        coordinator: BoschBuderusDataUpdateCoordinator,
        manager: RecordingsManager,
        spec: EntitySpec,
    ) -> None:
        self._manager, self._spec = manager, spec
        measure = spec.measure
        language = coordinator.hass.config.language
        boiler = boiler_heat(measure) and hybrid_plant(coordinator)
        self._attr_name = grouped_entity_name(
            coordinator, measure.anchor, entity_name(language, spec, boiler=boiler)
        )
        self._attr_unique_id = unique_id(coordinator.gateway.gateway_id, spec)
        self._attr_device_info = device_info_for_resource(coordinator, measure.anchor)
        device_class, unit, precision = _KINDS[measure.quantity]
        self._attr_device_class = device_class
        self._attr_native_unit_of_measurement = unit
        self._attr_suggested_display_precision = precision
        self._attr_entity_registry_enabled_default = spec.enabled_default
        self._release: Callable[[], None] | None = None

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self._release = self._manager.request(self._spec.key)
        self.async_on_remove(self._manager.add_listener(self._updated))

    async def async_will_remove_from_hass(self) -> None:
        if self._release is not None:
            self._release()
            self._release = None
        await super().async_will_remove_from_hass()

    @callback
    def _updated(self) -> None:
        self.async_write_ha_state()

    @property
    def available(self) -> bool:
        # H-B3-7: a value that does not exist (yet) is "unknown"; "unavailable"
        # only when the source cannot be reached: no value shown and no source
        # attempt attached to the recordings.
        return (
            self._manager.shown(self._spec) is not None
            or self._manager.coordinator() is not None
        )

    @property
    def native_value(self) -> float | None:
        shown = self._manager.shown(self._spec)
        return shown.value if shown is not None else None

    def _heat_pump_recorded(self) -> bool:
        """A hybrid system whose heat pump's own heat is shown apart: its own
        counters show it, or a series of its heat source has answered. A
        hybrid system known only from its plant kind, without an answered
        series, keeps the gateway's heat as it was."""
        coordinator = self._manager.coordinator()
        source = heat_pump_source(coordinator)
        if source is None:
            return False
        return heat_pump_source_basis(
            coordinator
        ) == "counters" or self._manager.heat_source_answered(source)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        shown = self._manager.shown(self._spec)
        measure = self._spec.measure
        attributes: dict[str, Any] = {"method": self._spec.method}
        if (
            measure.kind == "heat"
            and measure.heat_source is None
            and measure.mode in ("total", "ch", "dhw")
            and self._heat_pump_recorded()
        ):
            # A hybrid system: the gateway's heat is the boiler's; the heat
            # pump's own heat is recorded under its heat source.
            attributes["heat_generator"] = "boiler"
        if boiler_measure(measure):
            # P15.2: the burner and the boiler's own (auxiliary) electricity.
            attributes["heat_generator"] = "boiler"
        if measure.kind in ("heat", "eheater"):
            # A cascade whose auxiliary heater is not in these values says so.
            attributes.update(auxiliary_heater_note(self._manager.coordinator()))
        if shown is None:
            return attributes
        if shown.source == "counters":
            counter = self._manager.counter_entities.get(measure.key)
            derived = [counter] if counter else []
        else:
            derived = measure.derived_from()
        attributes.update(
            {
                "period_start": shown.start.isoformat(),
                # The last day of the period.
                "period_end": shown.end.fromordinal(
                    shown.end.toordinal() - 1
                ).isoformat(),
                "source": shown.source,
                "resolution": shown.resolution,
                "derived_from": derived,
            }
        )
        if shown.history_start is not None:
            # A value from the counters covers the period only from here on.
            attributes["counter_history_start"] = shown.history_start.isoformat()
        if shown.parts_missing:
            # Parts without any data in the period, counted as 0.
            attributes["parts_missing"] = list(shown.parts_missing)
        if shown.heater_share is not None:
            # P15.3: heater / (compressor + heater), calculated.
            attributes["calculated_electric_heater_share_percent"] = shown.heater_share
        if shown.hours is not None:
            # P77: yesterday as the plant recorded it. Fewer hours recorded
            # than the day has: the plant was off or not reachable for a
            # while, the value is incomplete. Fewer hours with a value than
            # recorded: hours with negative energy (a defrost) left out.
            recorded, in_day, own = shown.hours
            attributes["hours_recorded"] = recorded
            attributes["hours_in_day"] = in_day
            if own is not None:
                attributes["hours_with_value"] = own
        if shown.incomplete_days:
            # P77: days of the period the plant recorded only partly.
            attributes["incomplete_days"] = shown.incomplete_days
        return attributes
