"""Home Assistant test helpers from the installed test package.

From Home Assistant 2026.11 the helpers come with the official
``pytest-homeassistant`` package. The older supported releases use
``pytest-homeassistant-custom-component``, which provides the same helpers.
Tests import them from here so the suite runs on every supported release.
The recorder helpers are in ``ha_recorder_helpers`` and imported late.
"""

from __future__ import annotations

from importlib.util import find_spec
from typing import Any
from unittest.mock import patch

from homeassistant.components.climate import const as climate_const
from homeassistant.components.sensor import DATA_COMPONENT
from homeassistant.components.water_heater import const as water_heater_const

if find_spec("pytest_homeassistant") is not None:
    from pytest_homeassistant.common import (
        MockConfigEntry,
        async_fire_time_changed,
        flush_store,
        mock_restore_cache,
        mock_restore_cache_with_extra_data,
    )
else:  # Home Assistant before 2026.11
    from pytest_homeassistant_custom_component.common import (  # type: ignore[no-redef]
        MockConfigEntry,
        async_fire_time_changed,
        flush_store,
        mock_restore_cache,
        mock_restore_cache_with_extra_data,
    )

__all__ = [
    "TEMPERATURE_UNIT_CAPABILITY",
    "MockConfigEntry",
    "add_without_device",
    "async_fire_time_changed",
    "device_info_dict",
    "flush_store",
    "mock_restore_cache",
    "mock_restore_cache_with_extra_data",
]


# Home Assistant 2026.12 lists the temperature unit of climate and water heater
# entities among their capability attributes (also kept in the entity
# registry); before, it was a state attribute only. Detected by the feature.
TEMPERATURE_UNIT_CAPABILITY: dict[str, bool] = {
    "climate": hasattr(
        getattr(climate_const, "ClimateEntityCapabilityAttribute", None),
        "TEMPERATURE_UNIT",
    ),
    "water_heater": hasattr(
        getattr(water_heater_const, "WaterHeaterCapabilityAttribute", None),
        "TEMPERATURE_UNIT",
    ),
}


async def add_without_device(hass, sensor) -> None:
    """Add a resource sensor to the sensor component directly. Without a
    config entry it carries no device; Home Assistant 2027.8 refuses one."""
    with patch.object(type(sensor), "device_info", new=None):
        await hass.data[DATA_COMPONENT].async_add_entities([sensor])


def device_info_dict(info: Any) -> dict[str, Any]:
    """The set fields of a device info as a plain dictionary.

    Up to Home Assistant 2026.10 a device info is a TypedDict, a dictionary.
    From 2026.11 it is a dataclass; from 2026.12 reading it like a dictionary
    is deprecated and fails a test (``tests/helpers/deprecation_guard.py``).
    Its ``as_dict`` leaves out the unset fields, as the TypedDict did.
    """
    as_dict = getattr(info, "as_dict", None)
    return as_dict() if callable(as_dict) else dict(info)
