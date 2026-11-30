"""Temperature number entities: device class, display step and snapping.

Every number entity that holds a temperature carries the device class
``temperature`` (a temperature difference ``temperature_delta``), so Home
Assistant shows it in the unit of the user's unit system. Home Assistant
converts the value and the limits, but not the step: a step of 0.5 °C stays
"0.5" in °F. ``TemperatureNumber`` converts the step as a temperature
difference, and moves a value set in the other unit onto the nearest value of
the native grid, counted from the minimum: a whole value in °F, such as
120 °F, never lies exactly on a grid in °C (as the climate entities do). A
value within the limits stays within them, also where the maximum is not on
the grid (``numbers.snap_to_grid``). A value set in the native unit is passed
on unchanged, so the write rules still refuse one between two steps instead
of rounding it.
"""

from __future__ import annotations

from homeassistant.components.number import NumberDeviceClass, NumberEntity
from homeassistant.const import UnitOfTemperature
from homeassistant.util.unit_conversion import TemperatureDeltaConverter

from .numbers import snap_to_grid

__all__ = ["TemperatureNumber", "snap_to_grid", "temperature_device_class"]

_TEMPERATURE_UNITS = frozenset(UnitOfTemperature)
_TEMPERATURE_CLASSES = frozenset(
    {NumberDeviceClass.TEMPERATURE, NumberDeviceClass.TEMPERATURE_DELTA}
)


def temperature_device_class(
    unit: str | None, *, delta: bool = False
) -> NumberDeviceClass | None:
    """The device class of a number in ``unit`` (an HA unit), if a temperature."""
    if unit not in _TEMPERATURE_UNITS:
        return None
    if delta:
        return NumberDeviceClass.TEMPERATURE_DELTA
    return NumberDeviceClass.TEMPERATURE


class TemperatureNumber(NumberEntity):
    """A number entity whose temperature step follows the shown unit."""

    def _converted_units(self) -> tuple[str, str] | None:
        """The native and the shown unit, when Home Assistant converts."""
        if self.device_class not in _TEMPERATURE_CLASSES:
            return None
        native = self.native_unit_of_measurement
        shown = self.unit_of_measurement
        if (
            native is None
            or shown is None
            or native == shown
            or native not in _TEMPERATURE_UNITS
            or shown not in _TEMPERATURE_UNITS
        ):
            return None
        return native, shown

    def _calculate_step(self, min_value: float, max_value: float) -> float:
        step = super()._calculate_step(min_value, max_value)
        if (units := self._converted_units()) is None or self.native_step is None:
            return step
        # A step is a temperature difference: 0.5 °C is 0.9 °F, not 32.9 °F.
        return round(TemperatureDeltaConverter.convert(step, *units), 4)

    def convert_to_native_value(self, value: float) -> float:
        native = super().convert_to_native_value(value)
        if self._converted_units() is None:
            return native
        # X59: a maximum off the grid keeps a value within the limits.
        return snap_to_grid(
            native,
            self.native_min_value,
            self.native_step,
            minimum=self.native_min_value,
            maximum=self.native_max_value,
        )
