"""X106: the keys that make the unique IDs of the entities.

The description key of a reading's entity is part of its unique ID
(``<gateway>:<key>…``); a different key orphans the entity of every
installation. The platforms take it from here, not from another platform.
"""

from __future__ import annotations


def semantic_key(path: str, subkey: str | None) -> str:
    """The key of a reading: its path with ``:`` instead of ``/``, and the key of
    a value within it (``/a/b``, ``x`` → ``a:b:x``)."""
    normalized = path.strip("/").replace("/", ":")
    return f"{normalized}:{subkey}" if subkey else normalized


# P22/P94: the readings whose sensors keep a legacy unique ID
# (``<gateway>:gateway:<key>``): (path, key of the value) -> key.
LEGACY_KEYS: dict[tuple[str, str | None], str] = {
    ("/system/sensors/temperatures/outdoor_t1", None): "outdoor_temperature",
    ("/heatSources/actualSupplyTemperature", None): "supply_temperature",
    ("/heatSources/returnTemperature", None): "return_temperature",
    ("/dhwCircuits/dhw1/actualTemp", None): "hot_water_temperature",
    ("/heatSources/actualModulation", None): "modulation",
    ("/heatSources/systemPressure", None): "system_pressure",
    ("/heatingCircuits/hc1/overallStatus", None): "heating_status",
    ("/dhwCircuits/dhw1/overallStatus", None): "hot_water_status",
    ("/heatSources/emon/totalConsumption", "total_electricity"): "total_electricity",
    ("/heatSources/emon/totalConsumption", "outputProduced"): "total_heat_produced",
    ("/heatSources/emon/chConsumption", "total_electricity"): "heating_electricity",
    ("/heatSources/emon/chConsumption", "outputProduced"): "heating_heat_produced",
    ("/heatSources/emon/dhwConsumption", "total_electricity"): "hot_water_electricity",
    ("/heatSources/emon/dhwConsumption", "outputProduced"): "hot_water_heat_produced",
    ("/heatSources/emon/totalConsumption", "environmental_energy"): (
        "environmental_energy"
    ),
}
