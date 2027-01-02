"""L-19, L-20, R-10: settings of the zones and radio devices of a ConnectKey
zone controller (K30/K40 with an MX400 or similar; pure, no Home Assistant).

- The symbol of a zone (``/zones/zoneN/icon``) is a selection over exactly
  the values the gateway advertises (``allowedValues``), only where it
  reports the symbol as writable and only on a K30/K40 gateway (its reported
  device type, ``select.build_select_descriptions``), like the zone name
  and the zone assignment; disabled by default, written once and read back
  like every selection.
- The zone a radio device belongs to (``/devices/deviceN/zoneId``) is a
  selection over the zones the gateway lists (``/zones/list``), named after
  them (``/zones/zoneN/name``), only where it reports the value as
  writable; disabled by default. The name of a radio device stays read-only:
  the gateway reports it so.
- The zone names themselves are a text control (``program_names``,
  ``text.py``).

Pairing new radio devices stays in the app (it needs the device key).
Expected, untested on a real installation.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Final

from .circuit_controls import ZONE_LIST_PATH, zone_numbers
from .numbers import finite_number
from .pointt import Resource
from .unit_contracts import NUMBER_TYPES
from .write_policies import EnumWritePolicy
from .zone_radio_names import zone_number

ZONE_ICON_PATTERN: Final = r"^/zones/zone[1-9][0-9]?/icon$"
# L-20: the advertised symbols, whatever they are; disabled by default.
ZONE_ICON_POLICY: Final = EnumWritePolicy(
    ZONE_ICON_PATTERN,
    frozenset({"stringValue"}),
    frozenset(),
    enabled_by_default=False,
    ignored_options=frozenset({""}),
)
ENUM_POLICIES: Final = (ZONE_ICON_POLICY,)
ICON_KEY: Final = "zone_icon"
ASSIGNMENT_KEY: Final = "zone_assignment"

DEVICE_ZONE: Final = re.compile(r"^/devices/(device[1-9][0-9]{0,2})/zoneId$")
# More zones than any zone controller has: no selection (memory protection).
_MAX_ZONES: Final = 64


def zone_label(number: int, name: Resource | None) -> str:
    """The option of a zone: its number and its name, if it has one."""
    # Imported here: program_names reaches writes.py, which imports this module.
    from .program_names import display_name

    text = display_name(name)
    return f"{number}: {text}" if text else str(number)


def zone_options(resources: Mapping[str, Resource]) -> dict[str, int]:
    """The listed zones as options (label to number), in their order; empty
    without a valid, non-empty zone list."""
    numbers = zone_numbers(resources.get(ZONE_LIST_PATH))
    if not numbers or len(numbers) > _MAX_ZONES:
        return {}
    return {
        zone_label(number, resources.get(f"/zones/zone{number}/name")): number
        for number in sorted(numbers)
        if number >= 1
    }


def assignment_offered(resource: Resource | None) -> bool:
    """A zone assignment the gateway reports as writable, as a number."""
    return (
        resource is not None
        and DEVICE_ZONE.fullmatch(resource.path) is not None
        and resource.metadata.writable
        and resource.metadata.resource_type in NUMBER_TYPES
        and resource.has_value
        and not isinstance(resource.value, bool)
        and isinstance(resource.value, int | float)
    )


def assignment_refusal(resource: Resource, number: int) -> str | None:
    """Why a zone cannot be written, as a translation key, or None: outside
    the limits the gateway reports for the value."""
    minimum = finite_number(resource.metadata.minimum)
    maximum = finite_number(resource.metadata.maximum)
    if (minimum is not None and number < minimum) or (
        maximum is not None and number > maximum
    ):
        return "zone_assignment_outside_limits"
    return None


def current_zone(resource: Resource | None) -> int | None:
    """The zone a reading names (``zone_radio_names.zone_number``)."""
    return zone_number(resource)
