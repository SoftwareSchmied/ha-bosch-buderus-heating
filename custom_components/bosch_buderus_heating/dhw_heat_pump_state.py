"""L-06: the hot water state of a heat pump system (calculated).

One state for the whole system, like the heat pump card of the app:

- ``heating_up``: the compressor (``/heatSources/compressor/status``) or
  the electric heater (``/heatSources/Source/eHeater/status``) runs for hot
  water (``dhw``); this comes first;
- ``unknown``: no hot water circuit reports its boost state (``charge``),
  or none reports its active level (``currentTemperatureLevel``);
- ``off``: every hot water circuit reports the boost stopped (``stop``)
  and the active level ``off``;
- ``on`` otherwise.

On a system with a MID controller (component 158, L-11) the current
setpoint takes the place of the active level: unknown while no circuit
reports one, off while every circuit's is below 30 °C (expected, untested:
no such system has been observed). Values in any letter case. Calculated,
never read: one disabled diagnostic sensor per heat pump system (a system
that reports its compressor status) with hot water circuits.
Expected, untested on a real installation.
"""

from __future__ import annotations

import math
import re
from collections.abc import Callable, Iterable, Mapping
from typing import Any, Final

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity
from homeassistant.const import EntityCategory
from homeassistant.core import callback
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .coordinator import BoschBuderusDataUpdateCoordinator, Freshness
from .device import device_info_for_resource, grouped_entity_name
from .i18n import localize
from .legacy_holidays import SYSTEM_INFO_PATH, icom_components
from .platform_scope import DiscoveryLifecycle
from .pointt import Resource
from .unit_contracts import TEMPERATURE_UNITS

COMPRESSOR_PATH: Final = "/heatSources/compressor/status"
EHEATER_PATH: Final = "/heatSources/Source/eHeater/status"
HEATING_UP: Final = "heating_up"
ON: Final = "on"
OFF: Final = "off"
UNKNOWN: Final = "unknown"
STATES: Final = (HEATING_UP, ON, OFF, UNKNOWN)
KEY: Final = "hot_water_state_calculated"
# A MID system: a current setpoint below this (°C) counts as off.
MID_OFF_BELOW_C: Final = 30.0
_CIRCUIT: Final = re.compile(r"^(/dhwCircuits/dhw[0-9]+)/")

type Reader = Callable[[str], Resource | None]


def circuits(paths: Iterable[str]) -> tuple[str, ...]:
    """The hot water circuits among the paths, such as ``/dhwCircuits/dhw1``."""
    found = {match[1] for path in paths if (match := _CIRCUIT.match(path))}
    return tuple(sorted(found))


def _text(resource: Resource | None) -> str | None:
    if (
        resource is None
        or not resource.has_value
        or not isinstance(resource.value, str)
    ):
        return None
    return resource.value.strip().casefold()


def _celsius(resource: Resource | None) -> float | None:
    if resource is None or not resource.has_value:
        return None
    value = resource.value
    native = TEMPERATURE_UNITS.get(resource.metadata.unit or "C")
    if (
        isinstance(value, bool)
        or not isinstance(value, int | float)
        or not math.isfinite(value)
        or native not in ("°C", "°F")
    ):
        return None
    return float(value) if native == "°C" else (float(value) - 32.0) * 5 / 9


def state(read: Reader, roots: Iterable[str], *, mid: bool = False) -> str:
    """The hot water state of the system (see the module)."""
    if _text(read(COMPRESSOR_PATH)) == "dhw" or _text(read(EHEATER_PATH)) == "dhw":
        return HEATING_UP
    charges = [_text(read(f"{root}/charge")) for root in roots]
    if all(charge is None for charge in charges):
        return UNKNOWN
    if mid:
        setpoints = [_celsius(read(f"{root}/currentSetpoint")) for root in roots]
        if all(setpoint is None for setpoint in setpoints):
            return UNKNOWN
        below = all(
            setpoint is not None and setpoint < MID_OFF_BELOW_C
            for setpoint in setpoints
        )
    else:
        levels = [_text(read(f"{root}/currentTemperatureLevel")) for root in roots]
        if all(level is None for level in levels):
            return UNKNOWN
        below = all(level == OFF for level in levels)
    if all(charge == "stop" for charge in charges) and below:
        return OFF
    return ON


def offered(paths: Iterable[str]) -> bool:
    """A heat pump system (its compressor status) with hot water circuits."""
    known = set(paths)
    return COMPRESSOR_PATH in known and bool(circuits(known))


def track_dhw_state_sensor(
    entry: DiscoveryLifecycle,
    coordinator: BoschBuderusDataUpdateCoordinator,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """One sensor per system, once its readings are known."""
    added = False

    @callback
    def discover() -> None:
        nonlocal added
        if added or not offered({*coordinator.resources, *(coordinator.data or {})}):
            return
        added = True
        async_add_entities([DhwHeatPumpStateSensor(coordinator)])

    discover()
    entry.async_on_unload(coordinator.async_add_listener(discover))


class DhwHeatPumpStateSensor(
    CoordinatorEntity[BoschBuderusDataUpdateCoordinator], SensorEntity
):
    """The calculated hot water state (``state``); disabled by default."""

    _attr_has_entity_name = True
    _attr_device_class = SensorDeviceClass.ENUM
    _attr_translation_key = KEY
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_entity_registry_enabled_default = False
    _attr_icon = "mdi:water-boiler"

    def __init__(self, coordinator: BoschBuderusDataUpdateCoordinator) -> None:
        super().__init__(coordinator)
        self._attr_options = list(STATES)
        self._attr_unique_id = f"{coordinator.gateway.gateway_id}:heatSources:{KEY}"
        self._attr_name = grouped_entity_name(
            coordinator,
            COMPRESSOR_PATH,
            localize(
                coordinator.hass.config.language,
                "Warmwasser-Zustand (berechnet)",
                "Hot water state (calculated)",
            ),
        )

    @property
    def resource_path(self) -> str:
        """The reading this entity follows (``entity_use``)."""
        return COMPRESSOR_PATH

    @property
    def extra_resource_paths(self) -> tuple[str, ...]:
        """The readings it combines, read as usual while it is shown (O51)."""
        return (
            EHEATER_PATH,
            *(
                f"{root}/{name}"
                for root in self._roots()
                for name in ("charge", "currentTemperatureLevel", "currentSetpoint")
            ),
        )

    def _read(self, path: str) -> Resource | None:
        snapshot = self.coordinator.display_snapshot(path)
        if (
            snapshot is None
            or not snapshot.available
            or snapshot.freshness is not Freshness.FRESH
        ):
            return None
        return snapshot.resource

    def _roots(self) -> tuple[str, ...]:
        return circuits({*self.coordinator.resources, *(self.coordinator.data or {})})

    def _mid(self) -> bool:
        """The component list (read rarely) counts while it is shown."""
        shown = self.coordinator.display_snapshot(SYSTEM_INFO_PATH)
        resource = shown.resource if shown is not None and shown.available else None
        return icom_components(resource).mid

    @property
    def native_value(self) -> str:
        return state(self._read, self._roots(), mid=self._mid())

    @property
    def extra_state_attributes(self) -> Mapping[str, Any]:
        return {"value_source": "calculated"}

    @property
    def device_info(self) -> DeviceInfo:
        return device_info_for_resource(self.coordinator, COMPRESSOR_PATH)
