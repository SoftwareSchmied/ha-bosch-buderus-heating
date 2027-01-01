"""Calculated states of a ventilation unit and of a solar circuit.

* Air quality level (L-40): the carbon dioxide of a ventilation zone
  (``maxIndoorAirQuality``, ppm) as good up to 1100, moderate up to 1700 and
  poor above; a placeholder (below 0, 65535) is no level. Disabled by
  default.
* Solar state (L-41): what a solar circuit does for the hot water tank, from
  whether the tank reached its maximum temperature, the tank temperature at
  the bottom, the hot water setpoint of the first hot water circuit (0 while
  its mode is off) and the modulation of the solar pump:

  1. maximum temperature reached: ``tank_maximum_reached``;
  2. with the bottom temperature and a setpoint above 0: the tank is ready
     when the bottom temperature reaches the setpoint; the pump running and
     ready: ``hot_water_ready_heating_up``, the pump running:
     ``heating_up``, ready: ``hot_water_ready``, else no state;
  3. without them: the pump running is ``heating_up``, else no state.

  Disabled by default.

Both send no request: they use readings the integration reads anyway
(``derived_inputs``) and list them in the attribute ``derived_from``.
"""

from __future__ import annotations

import re
from functools import partial
from typing import TYPE_CHECKING, Any, Final

from homeassistant.components.sensor import SensorDeviceClass

from .derived_inputs import Trace, number, read
from .derived_sensors import _CalculatedSensor
from .device import device_info_for_resource
from .i18n import localize
from .reading_placeholders import is_placeholder

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping

    from homeassistant.helpers.device_registry import DeviceInfo
    from homeassistant.helpers.entity import Entity

    from .coordinator import BoschBuderusDataUpdateCoordinator
    from .derived_inputs import Input

AIR_QUALITY: Final = re.compile(r"^/ventilation/zone[^/]+/maxIndoorAirQuality$")
GOOD: Final = "good"
MODERATE: Final = "moderate"
POOR: Final = "poor"
AIR_QUALITY_LEVELS: Final = (GOOD, MODERATE, POOR)
# The upper limits of the good and the moderate level, in ppm.
GOOD_MAX_PPM: Final = 1100.0
MODERATE_MAX_PPM: Final = 1700.0

SOLAR_CIRCUIT: Final = re.compile(r"^(/solarCircuits/[^/]+)/pumpModulation$")
TANK_MAXIMUM: Final = "tank_maximum_reached"
READY_HEATING_UP: Final = "hot_water_ready_heating_up"
HEATING_UP: Final = "heating_up"
READY: Final = "hot_water_ready"
SOLAR_STATES: Final = (TANK_MAXIMUM, READY_HEATING_UP, HEATING_UP, READY)
# The first hot water circuit, whose setpoint the tank is compared with.
DHW_SETPOINT: Final = "/dhwCircuits/dhw1/currentSetpoint"
DHW_MODE: Final = "/dhwCircuits/dhw1/operationMode"
_REACHED: Final = frozenset({"yes", "true", "on", "1"})


def air_quality_level(ppm: float | None, path: str = "") -> str | None:
    """The level of a carbon dioxide reading; None without a reading or for a
    placeholder."""
    if ppm is None or is_placeholder(path, None, ppm) or ppm < 0:
        return None
    if ppm <= GOOD_MAX_PPM:
        return GOOD
    if ppm <= MODERATE_MAX_PPM:
        return MODERATE
    return POOR


def maximum_reached(value: object) -> bool | None:
    """Whether the tank reached its maximum temperature ("yes", in any
    letter case, or true/on/1); None without a reading."""
    if value is None:
        return None
    if isinstance(value, bool):
        return value
    if isinstance(value, int | float):
        return value == 1
    return str(value).strip().lower() in _REACHED


def solar_state(
    reached: bool | None,
    bottom: float | None,
    setpoint: float | None,
    pump: float | None,
) -> str | None:
    """The state of a solar circuit, or None when it has none."""
    if reached:
        return TANK_MAXIMUM
    pumping = pump is not None and pump > 0
    if bottom is not None and setpoint is not None and setpoint > 0:
        ready = bottom >= setpoint
        if pumping and ready:
            return READY_HEATING_UP
        if pumping:
            return HEATING_UP
        return READY if ready else None
    return HEATING_UP if pumping else None


def _dhw_off(reading: Input | None) -> bool:
    value = reading.value if reading is not None else None
    return isinstance(value, str) and value.strip().lower() == "off"


class AirQualityLevelSensor(_CalculatedSensor):
    """The carbon dioxide of a ventilation zone as good, moderate or poor."""

    _attr_device_class = SensorDeviceClass.ENUM
    _attr_entity_registry_enabled_default = False

    def __init__(
        self, coordinator: BoschBuderusDataUpdateCoordinator, path: str
    ) -> None:
        super().__init__(
            coordinator,
            path,
            "calculated_air_quality_level",
            localize(
                coordinator.hass.config.language,
                "Luftqualität (Stufe, berechnet)",
                "Air quality level (calculated)",
            ),
            (path,),
        )
        self._attr_options = list(AIR_QUALITY_LEVELS)

    @property
    def available(self) -> bool:
        """While the carbon dioxide reading is current; a placeholder shows
        as unknown."""
        return read(self.coordinator, self.resource_path) is not None

    def _derive(self) -> tuple[Any, dict[str, object] | None]:
        trace = Trace()
        ppm = number(trace.note(read(self.coordinator, self.resource_path)))
        level = air_quality_level(ppm, self.resource_path)
        if level is None:
            return None, None
        return level, {"derived_from": trace.attribute()}


class SolarStateSensor(_CalculatedSensor):
    """What a solar circuit does for the hot water tank."""

    KEY = "calculated_solar_state"
    MADE_FROM = (SOLAR_CIRCUIT,)
    _attr_device_class = SensorDeviceClass.ENUM
    _attr_entity_registry_enabled_default = False

    def __init__(
        self, coordinator: BoschBuderusDataUpdateCoordinator, root: str
    ) -> None:
        self._root = root
        self._reached = root + "/maxTemperatureReached"
        self._bottom = root + "/dhwTankBottomTemperature"
        self._pump = root + "/pumpModulation"
        super().__init__(
            coordinator,
            root,
            self.KEY,
            localize(
                coordinator.hass.config.language,
                "Solarzustand (berechnet)",
                "Solar state (calculated)",
            ),
            (self._reached, self._bottom, self._pump, DHW_SETPOINT, DHW_MODE),
        )
        self._attr_options = list(SOLAR_STATES)

    @property
    def device_info(self) -> DeviceInfo:
        return device_info_for_resource(self.coordinator, self._pump)

    @property
    def available(self) -> bool:
        """While the pump modulation or the maximum temperature flag is
        current; without a state the value is unknown."""
        return any(
            read(self.coordinator, path) is not None
            for path in (self._pump, self._reached)
        )

    def _derive(self) -> tuple[Any, dict[str, object] | None]:
        trace = Trace()
        coordinator = self.coordinator
        reached_reading = trace.note(read(coordinator, self._reached))
        reached = maximum_reached(
            reached_reading.value if reached_reading is not None else None
        )
        pump = number(trace.note(read(coordinator, self._pump)))
        bottom = setpoint = None
        if not reached:
            bottom = number(trace.note(read(coordinator, self._bottom)))
            setpoint = number(trace.note(read(coordinator, DHW_SETPOINT)))
            if setpoint is not None and _dhw_off(
                trace.note(read(coordinator, DHW_MODE))
            ):
                setpoint = 0.0
        state = solar_state(reached, bottom, setpoint, pump)
        if state is None:
            return None, None
        return state, {"derived_from": trace.attribute()}


def candidates(
    coordinator: BoschBuderusDataUpdateCoordinator,
    resources: Mapping[str, object] | None = None,
) -> list[tuple[str, Callable[[], Entity]]]:
    """The air quality level of each ventilation zone that reports its carbon
    dioxide and the solar state of each solar circuit that reports its pump
    modulation, by a stable key; of ``resources`` (the delivered inputs,
    ``derived_sensors._all_candidates``) or else of the coordinator."""
    found: list[tuple[str, Callable[[], Entity]]] = []
    if resources is None:
        resources = getattr(coordinator, "resources", None) or {}
    for path in sorted(resources):
        if AIR_QUALITY.fullmatch(path):
            found.append(
                (
                    f"air_quality:{path}",
                    partial(AirQualityLevelSensor, coordinator, path),
                )
            )
        elif match := SOLAR_CIRCUIT.fullmatch(path):
            found.append(
                (f"solar:{match[1]}", partial(SolarStateSensor, coordinator, match[1]))
            )
    return found
