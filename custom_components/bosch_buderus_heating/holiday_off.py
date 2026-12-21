"""L-24: whether a circuit is off during the holiday it reports (calculated).

An iCom holiday slot (``/system/holidayModes/hmN``) names what the heating
circuits (``hcMode``) and the hot water (``dhwMode``) do during it. A
circuit reports the holiday it follows itself (``…/holidayMode/activated``:
the slot ``hmN``, or an empty text or "off" outside a holiday). Together
they say whether the circuit is off during its holiday:

- off (on): the circuit follows a slot whose mode for it reads "off" (any
  case);
- not off: the circuit is outside a holiday, or its slot names another mode;
- unknown: the circuit's report is unknown, or it follows a holiday without
  a slot (a CAN circuit reports "on"), or the slot's mode is not read.

Cooling is always off during a holiday (attribute ``cooling_off`` of a
heating circuit). The value is calculated from these readings, never read;
one disabled diagnostic binary sensor per circuit that reports its holiday.
Expected, untested on a real installation.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping
from typing import Any, Final

from homeassistant.components.binary_sensor import BinarySensorEntity
from homeassistant.const import EntityCategory
from homeassistant.core import callback
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .coordinator import BoschBuderusDataUpdateCoordinator, Freshness
from .device import device_info_for_resource, grouped_entity_name
from .i18n import localize
from .legacy_holidays import reported_holiday
from .platform_scope import DiscoveryLifecycle
from .pointt import Resource
from .resource_catalog import HOLIDAY_REPORTED_PATTERN

_REPORTED: Final = re.compile(HOLIDAY_REPORTED_PATTERN)
_SLOT: Final = re.compile(r"hm([1-9][0-9]{0,2})", re.IGNORECASE)
ACTIVATED_SUFFIX: Final = "/holidayMode/activated"
SLOT_ROOT: Final = "/system/holidayModes"
KEY_SUFFIX: Final = "holiday_off"

type Reader = Callable[[str], Resource | None]


def _text(resource: Resource | None) -> str | None:
    if (
        resource is None
        or not resource.has_value
        or resource.has_values
        or not isinstance(resource.value, str)
    ):
        return None
    return resource.value.strip()


def slot_field(circuit: str) -> str:
    """The field of a holiday slot that names the mode of this circuit."""
    return "dhwMode" if circuit.startswith("/dhwCircuits/") else "hcMode"


def holiday_off(circuit: str, read: Reader) -> bool | None:
    """Whether ``circuit`` (``/heatingCircuits/hcN`` or
    ``/dhwCircuits/dhwN``) is off during the holiday it reports."""
    reported = read(f"{circuit}{ACTIVATED_SUFFIX}")
    state = reported_holiday(reported)
    if state is not True:
        return state if state is None else False
    slot = _SLOT.fullmatch(_text(reported) or "")
    if slot is None:
        return None  # a holiday without a slot (a CAN circuit's "on")
    mode = _text(read(f"{SLOT_ROOT}/hm{slot[1]}/{slot_field(circuit)}"))
    if not mode:
        return None
    return mode.casefold() == "off"


def circuit_of(path: str) -> str | None:
    """The circuit of a reported holiday path, else None."""
    if _REPORTED.fullmatch(path) is None:
        return None
    return path.removesuffix(ACTIVATED_SUFFIX)


def track_holiday_off_sensors(
    entry: DiscoveryLifecycle,
    coordinator: BoschBuderusDataUpdateCoordinator,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """One sensor per circuit, once the circuit's holiday report is known."""
    seen: set[str] = set()

    @callback
    def discover() -> None:
        paths = {
            *coordinator.resources,
            *(coordinator.data or {}),
            *coordinator.icom_supplement_resources(),
        }
        additions = []
        for path in sorted(paths):
            circuit = circuit_of(path)
            if circuit is None or circuit in seen:
                continue
            seen.add(circuit)
            additions.append(HolidayOffBinarySensor(coordinator, circuit))
        if additions:
            async_add_entities(additions)

    discover()
    entry.async_on_unload(coordinator.async_add_listener(discover))


class HolidayOffBinarySensor(
    CoordinatorEntity[BoschBuderusDataUpdateCoordinator], BinarySensorEntity
):
    """Whether a circuit is off during its holiday (``holiday_off``),
    calculated; disabled by default."""

    _attr_has_entity_name = True
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_entity_registry_enabled_default = False
    _attr_icon = "mdi:bag-suitcase-off-outline"

    def __init__(
        self, coordinator: BoschBuderusDataUpdateCoordinator, circuit: str
    ) -> None:
        super().__init__(coordinator)
        self._circuit = circuit
        self._path = f"{circuit}{ACTIVATED_SUFFIX}"
        key = circuit.strip("/").replace("/", ":")
        self._attr_unique_id = f"{coordinator.gateway.gateway_id}:{key}:{KEY_SUFFIX}"
        self._attr_name = grouped_entity_name(
            coordinator,
            self._path,
            localize(
                coordinator.hass.config.language,
                "Im Urlaub aus (berechnet)",
                "Off during holiday (calculated)",
            ),
        )

    @property
    def resource_path(self) -> str:
        """The reading this entity follows (``entity_use``)."""
        return self._path

    def _read(self, path: str) -> Resource | None:
        snapshot = self.coordinator.display_snapshot(path)
        if (
            snapshot is None
            or not snapshot.available
            or snapshot.freshness is not Freshness.FRESH
        ):
            return None
        return snapshot.resource

    @property
    def available(self) -> bool:
        return super().available and self._read(self._path) is not None

    @property
    def is_on(self) -> bool | None:
        return holiday_off(self._circuit, self._read)

    @property
    def extra_state_attributes(self) -> Mapping[str, Any] | None:
        if not self._circuit.startswith("/heatingCircuits/"):
            return None
        # Cooling is always off during a holiday.
        return {"cooling_off": reported_holiday(self._read(self._path))}

    @property
    def device_info(self) -> DeviceInfo:
        return device_info_for_resource(self.coordinator, self._path)
