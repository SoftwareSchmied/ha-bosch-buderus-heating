"""P22.1: the supply temperature of a heating circuit under its two names.

Some K30/K40 gateways report the measured supply temperature of a heating
circuit as ``/heatingCircuits/hcN/actualSupplyTemp``; on them the usual
``actualSupplyTemperature`` answers 404. Both names are one reading: its
sensor has the unique ID of the usual name, whichever name the gateway
reports, and the calculated values take the one the circuit has. A circuit
that reports both shows the usual name; the short one then gives no second
entity. The short name is read only where the gateway lists it.

Pure logic without Home Assistant imports.
"""

from __future__ import annotations

import re
from collections.abc import Container, Iterable
from typing import Final

SUPPLY_LEAF: Final = "actualSupplyTemperature"
SUPPLY_ALIAS_LEAF: Final = "actualSupplyTemp"
_ALIAS: Final = re.compile(r"^(/heatingCircuits/[^/]+)/actualSupplyTemp$")


def is_supply_alias(path: str) -> bool:
    """Whether ``path`` is the short name of a circuit's supply temperature."""
    return _ALIAS.fullmatch(path) is not None


def canonical_supply_path(path: str) -> str:
    """The usual name for the short one; any other path as it is."""
    match = _ALIAS.fullmatch(path)
    return f"{match[1]}/{SUPPLY_LEAF}" if match is not None else path


# The disabled diagnostic sensor that earlier versions created for the short
# name while it was unknown; its value now shows under the usual name.
_FORMER_ALIAS_SENSOR: Final = re.compile(
    r"^(?P<gateway>[^:]+):heatingCircuits:[^:]+:actualSupplyTemp$"
)


def is_former_alias_sensor(
    domain: str, unique_id: str, gateway_ids: Iterable[str]
) -> bool:
    """Whether a registry entry is the earlier sensor of the short name on
    one of these gateways; no other entity matches."""
    match = _FORMER_ALIAS_SENSOR.fullmatch(unique_id)
    return (
        domain == "sensor"
        and match is not None
        and match.group("gateway") in set(gateway_ids)
    )


def usual_sensor_unique_id(unique_id: str) -> str:
    """The unique ID of the usual name for the earlier sensor of the short
    one (``is_former_alias_sensor``)."""
    return unique_id.removesuffix(SUPPLY_ALIAS_LEAF) + SUPPLY_LEAF


def circuit_supply_path(root: str, present: Container[str]) -> str | None:
    """The supply temperature path the circuit ``root`` has, the usual name
    first; None without either."""
    for leaf in (SUPPLY_LEAF, SUPPLY_ALIAS_LEAF):
        if (path := f"{root}/{leaf}") in present:
            return path
    return None
