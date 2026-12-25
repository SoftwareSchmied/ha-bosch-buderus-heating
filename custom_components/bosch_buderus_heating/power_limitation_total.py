"""L-01: whether the power of a heat pump is limited at all (calculated).

The integration shows the single readings: whether a power limitation
(``/system/powerLimitation/active``) or the power guard
(``/system/powerGuard/active``) is active, and which parts a power
constraint affects (``/system/powerConstraints/affectedDomain/<domain>``).
Like the app, one binary sensor combines them:

- a hybrid system: on while the power limitation reads "on";
- every other system: on while the power limitation or the power guard
  reads "on", or the auxiliary heater of the heating, of the hot water tank
  or of the primary circuit, or the refrigerant circuit is limited
  (``powerElecLimitation``, ``powerGuard`` or ``powerPeakShaving``). The
  heating, cooling, hot water and pool domains do not count, as in the app.

Values in any letter case. Off while at least one of these readings is
current and none of them limits; unknown without any. Calculated, never
read; one disabled sensor per gateway that reports one of the readings.
Expected, untested on a real installation.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable, Mapping
from typing import Any, Final

from homeassistant.components.binary_sensor import BinarySensorEntity
from homeassistant.core import callback
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .coordinator import BoschBuderusDataUpdateCoordinator, Freshness
from .device import device_info_for_resource, grouped_entity_name
from .i18n import localize
from .platform_scope import DiscoveryLifecycle
from .pointt import Resource

LIMITATION_PATH: Final = "/system/powerLimitation/active"
GUARD_PATH: Final = "/system/powerGuard/active"
_DOMAIN_ROOT: Final = "/system/powerConstraints/affectedDomain/"
# The domains the app counts (not ch, cooling, dhw or pool).
DOMAIN_PATHS: Final = tuple(
    _DOMAIN_ROOT + domain
    for domain in (
        "additionalHeaterCh",
        "additionalHeaterDhwTank",
        "additionalHeaterPrimaryCircuit",
        "refrigerantCircuit",
    )
)
# The limiting states of a domain, by their letters without case.
_LIMITING: Final = frozenset({"powereleclimitation", "powerguard", "powerpeakshaving"})
INPUT_PATHS: Final = (LIMITATION_PATH, GUARD_PATH, *DOMAIN_PATHS)
KEY: Final = "power_limitation_total"

type Reader = Callable[[str], Resource | None]


def _text(resource: Resource | None) -> str | None:
    if (
        resource is None
        or not resource.has_value
        or not isinstance(resource.value, str)
    ):
        return None
    return resource.value.strip()


def _on(resource: Resource | None) -> bool | None:
    text = _text(resource)
    return None if text is None else text.casefold() == "on"


def _limiting(resource: Resource | None) -> bool | None:
    text = _text(resource)
    if text is None:
        return None
    return re.sub(r"[^a-z]", "", text.casefold()) in _LIMITING


def limited(read: Reader, *, hybrid: bool) -> bool | None:
    """Whether the power is limited (see the module), None without any
    current reading."""
    results: list[bool | None] = [_on(read(LIMITATION_PATH))]
    if not hybrid:
        results.append(_on(read(GUARD_PATH)))
        results.extend(_limiting(read(path)) for path in DOMAIN_PATHS)
    if any(result is True for result in results):
        return True
    if any(result is False for result in results):
        return False
    return None


def offered(paths: Iterable[str]) -> bool:
    """Whether the gateway reports one of the readings."""
    return any(path in INPUT_PATHS for path in paths)


def track_power_limitation_sensor(
    entry: DiscoveryLifecycle,
    coordinator: BoschBuderusDataUpdateCoordinator,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """One sensor per gateway, once one of its readings is known."""
    added = False

    @callback
    def discover() -> None:
        nonlocal added
        if added or not offered({*coordinator.resources, *(coordinator.data or {})}):
            return
        added = True
        async_add_entities([PowerLimitationTotalBinarySensor(coordinator)])

    discover()
    entry.async_on_unload(coordinator.async_add_listener(discover))


class PowerLimitationTotalBinarySensor(
    CoordinatorEntity[BoschBuderusDataUpdateCoordinator], BinarySensorEntity
):
    """Whether the heat pump's power is limited (``limited``), calculated;
    disabled by default."""

    _attr_has_entity_name = True
    _attr_entity_registry_enabled_default = False
    _attr_icon = "mdi:transmission-tower-off"

    def __init__(self, coordinator: BoschBuderusDataUpdateCoordinator) -> None:
        super().__init__(coordinator)
        # Its inputs stay read as usual while it is shown (O51).
        self.extra_resource_paths: tuple[str, ...] = INPUT_PATHS
        self._attr_unique_id = f"{coordinator.gateway.gateway_id}:system:{KEY}"
        self._attr_name = grouped_entity_name(
            coordinator,
            LIMITATION_PATH,
            localize(
                coordinator.hass.config.language,
                "Leistungsbegrenzung gesamt (berechnet)",
                "Power limitation total (calculated)",
            ),
        )

    @property
    def resource_path(self) -> str:
        """The reading this entity follows (``entity_use``)."""
        return LIMITATION_PATH

    def _read(self, path: str) -> Resource | None:
        snapshot = self.coordinator.display_snapshot(path)
        if (
            snapshot is None
            or not snapshot.available
            or snapshot.freshness is not Freshness.FRESH
        ):
            return None
        return snapshot.resource

    def _hybrid(self) -> bool:
        from .burner_share import hybrid_plant

        try:
            return hybrid_plant(self.coordinator)
        except Exception:  # without a plant kind, the heat pump rule
            return False

    @property
    def available(self) -> bool:
        return super().available and self.is_on is not None

    @property
    def is_on(self) -> bool | None:
        return limited(self._read, hybrid=self._hybrid())

    @property
    def extra_state_attributes(self) -> Mapping[str, Any]:
        return {"value_source": "calculated"}

    @property
    def device_info(self) -> DeviceInfo:
        return device_info_for_resource(self.coordinator, LIMITATION_PATH)
