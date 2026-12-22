"""L-27: how many radio room devices a zone controller has, and may have.

A ConnectKey zone controller (for example an MX400 behind a K40 gateway)
reports in ``/devices/inclusionWhitelist`` one entry per kind of radio room
device: the device kinds it takes (the ``type`` of each ``sgtinPattern``,
such as ``IUFH_24V``), the heating circuit it is assigned to
(``assignedHC``, often "unassigned"), the devices registered
(``actualDevices``) and the most it supports (``maxSupportedDevices``).
Each number is a diagnostic sensor, disabled by default, named after the
device kinds of its entry and its heating circuit, where it names one (or,
without any device kinds, after its heating circuit alone). Its key (and
unique ID) names the heating circuit only where two entries take the same
device kinds, so an entry without such a twin keeps its sensors when it is
assigned to a circuit later (from "unassigned" to hc1). The
patterns themselves are radio identifiers and stay private: they are never
shown. A whole number is also read when the gateway sends it as text ("3");
a negative, fractional or missing number is no reading. Two entries with the
same key give no sensor (no guess which one counts). Room controllers (RRC)
report their devices differently and get none of these sensors. Expected,
untested on a real installation.
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Mapping
from dataclasses import dataclass
from typing import ClassVar, Final

from homeassistant.components.sensor import SensorEntity, SensorStateClass
from homeassistant.const import EntityCategory
from homeassistant.core import callback
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .coordinator import BoschBuderusDataUpdateCoordinator
from .device import device_info_for_resource, grouped_entity_name
from .heating_climate import valid_resource
from .i18n import localize
from .numbers import finite_number_or_text
from .platform_scope import DiscoveryLifecycle
from .pointt import Resource
from .writes import context_of

PATH: Final = "/devices/inclusionWhitelist"
ACTUAL: Final = "actualDevices"
MAXIMUM: Final = "maxSupportedDevices"
FIELDS: Final = (ACTUAL, MAXIMUM)
# A plausible bound of radio room devices per circuit (memory protection).
_MAX_DEVICES: Final = 1000
_MAX_ENTRIES: Final = 32
_CIRCUIT: Final = re.compile(r"^(?:hc)?([1-9][0-9]?)$", re.IGNORECASE)
_KIND: Final = re.compile(r"^[A-Za-z0-9_]{1,32}$")
_MAX_PATTERNS: Final = 64
_MAX_KEY: Final = 64


def label(field: str, language: object) -> str:
    """The name of a number of an entry, in the language of Home Assistant."""
    if field == ACTUAL:
        return localize(
            language, "Einzelraumgeräte angemeldet", "Single-room devices registered"
        )
    return localize(language, "Einzelraumgeräte maximal", "Single-room devices maximum")


def circuit_key(value: object) -> str | None:
    """The heating circuit of an entry: ``hc1`` for "hc1", "HC1" or "1";
    None for anything else (such as "unassigned")."""
    if not isinstance(value, str):
        return None
    match = _CIRCUIT.fullmatch(value.strip())
    return f"hc{int(match.group(1))}" if match is not None else None


def device_kinds(row: Mapping[str, object]) -> tuple[str, ...]:
    """The device kinds an entry takes (only the ``type`` of its patterns,
    never the pattern), sorted; empty without a valid one."""
    patterns = row.get("sgtinPattern")
    if not isinstance(patterns, list | tuple):
        return ()
    kinds = {
        item["type"].strip()
        for item in patterns[:_MAX_PATTERNS]
        if isinstance(item, dict)
        and isinstance(item.get("type"), str)
        and _KIND.fullmatch(item["type"].strip())
    }
    return tuple(sorted(kinds))


@dataclass(frozen=True, slots=True)
class InclusionEntry:
    """One entry of the list: its numbers, device kinds and circuit."""

    numbers: Mapping[str, int | None]
    kinds: tuple[str, ...]
    circuit: str | None


def entry_key(row: Mapping[str, object], *, twin: bool = False) -> str | None:
    """The stable key of an entry: its device kinds (``etrv``); for a ``twin``
    (another entry takes the same kinds) also its heating circuit, where it
    names one (``etrv_hc1``), so two entries of the same kinds on two circuits
    keep two keys. Without device kinds its circuit alone."""
    circuit = circuit_key(row.get("assignedHC"))
    if kinds := device_kinds(row):
        key = "_".join(kind.casefold() for kind in kinds)[:_MAX_KEY]
        return f"{key}_{circuit}" if twin and circuit is not None else key
    return circuit


def _count(value: object) -> int | None:
    number = None if isinstance(value, bool) else finite_number_or_text(value)
    if number is None or not number.is_integer() or not 0 <= number <= _MAX_DEVICES:
        return None
    return int(number)


def entries(resource: Resource | None) -> dict[str, InclusionEntry]:
    """Every entry by its key; an entry without a key is left out, an invalid
    number is None. Two entries with one key leave it out."""
    if resource is None or not resource.has_value:
        return {}
    rows = resource.value
    if not isinstance(rows, list | tuple):
        return {}
    valid = [row for row in rows[:_MAX_ENTRIES] if isinstance(row, dict)]
    # L-27: only entries of the same device kinds are told apart by circuit.
    kinds_seen = Counter(kinds for row in valid if (kinds := device_kinds(row)))
    result: dict[str, InclusionEntry] = {}
    twice: set[str] = set()
    for row in valid:
        twin = kinds_seen[device_kinds(row)] > 1
        if (key := entry_key(row, twin=twin)) is None:
            continue
        if key in result:
            twice.add(key)
            continue
        result[key] = InclusionEntry(
            {field: _count(row.get(field)) for field in FIELDS},
            device_kinds(row),
            circuit_key(row.get("assignedHC")),
        )
    for key in twice:
        del result[key]
    return result


class ZoneInclusionSensor(
    CoordinatorEntity[BoschBuderusDataUpdateCoordinator], SensorEntity
):
    """One number of one entry of the inclusion list."""

    _attr_has_entity_name = True
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_entity_registry_enabled_default = False
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_icon = "mdi:access-point-network"
    fields: ClassVar[tuple[str, ...]] = FIELDS

    def __init__(
        self,
        coordinator: BoschBuderusDataUpdateCoordinator,
        key: str,
        entry: InclusionEntry,
        field: str,
    ) -> None:
        super().__init__(coordinator)
        self.key = key
        self.field = field
        self._attr_unique_id = (
            f"{coordinator.gateway.gateway_id}:devices:inclusionWhitelist:{key}:{field}"
        )
        text = label(field, coordinator.hass.config.language)
        if entry.kinds:
            self._group_path = PATH
            parts = (*entry.kinds, *((entry.circuit.upper(),) if entry.circuit else ()))
            self._attr_name = f"{text} ({', '.join(parts)})"
        else:
            # Without device kinds the key is the circuit (``entry_key``).
            self._group_path = f"/heatingCircuits/{key}/{field}"
            self._attr_name = grouped_entity_name(coordinator, self._group_path, text)

    def _value(self) -> int | None:
        entry = entries(valid_resource(self.coordinator, PATH)).get(self.key)
        return entry.numbers.get(self.field) if entry is not None else None

    @property
    def available(self) -> bool:
        return self._value() is not None

    @property
    def native_value(self) -> int | None:
        return self._value()

    @property
    def device_info(self) -> DeviceInfo:
        return device_info_for_resource(self.coordinator, self._group_path)


def track_zone_inclusion(
    entry: DiscoveryLifecycle,
    coordinator: BoschBuderusDataUpdateCoordinator,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add both sensors of every entry the list holds, once."""
    seen: set[str] = set()

    @callback
    def discover() -> None:
        if context_of(coordinator).rrc_plant:
            return
        snapshot = (coordinator.data or {}).get(PATH)
        resource = snapshot.resource if snapshot is not None else None
        if resource is None:
            resource = coordinator.stored_resources().get(PATH)
        additions: list[ZoneInclusionSensor] = []
        for key, item in entries(resource).items():
            if key in seen:
                continue
            seen.add(key)
            additions.extend(
                ZoneInclusionSensor(coordinator, key, item, field) for field in FIELDS
            )
        if additions:
            async_add_entities(additions)

    discover()
    entry.async_on_unload(coordinator.async_add_listener(discover))
