"""RRC 2.0 entities of the energy view (P14.5, P14.7, P14.9).

``rrc_platforms.track`` calls the tracker of each platform listed in
``TRACKERS`` once per coordinator. The selections of the gas unit and gas
type and the numbers of the goals and prices come from the generic
platforms (``rrc_contract_energy``); this module adds what they cannot show:

- the electricity of the last 24 hours and the daily average of the last
  30 days (``/energy/electricity/dayAverage``, ``monthAverage``), disabled
  sensors in the unit the controller reports (kWh without one); which
  device they measure is not known;
- the correction factor of the boiler values (``/energy/offset``), a
  disabled diagnostic sensor in %;
- the currency, decoded (a disabled sensor) and, where the controller lists
  the currencies, a selection that writes the listed value;
- the night tariff switch over the two values the controller lists, and
  its start and end as times (whole minutes after midnight).

Each entity exists only once its path was read and the controller does not
report it unavailable or unused. Everything is expected, untested on a real
installation.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import time
from types import MappingProxyType
from typing import Any, Final, Literal

from homeassistant.components.select import SelectEntity, SelectEntityDescription
from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.components.switch import SwitchEntity, SwitchEntityDescription
from homeassistant.components.time import TimeEntity, TimeEntityDescription
from homeassistant.const import PERCENTAGE, EntityCategory, Platform, UnitOfEnergy
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from . import rrc_contracts
from .const import DOMAIN
from .control import async_set_control, track_rrc_entities
from .control_presentation import control_name
from .coordinator import BoschBuderusDataUpdateCoordinator, Freshness
from .device import device_info_for_resource
from .held_readings import cloud_usable, held_snapshot
from .numbers import finite_number as _number
from .platform_scope import DiscoveryLifecycle
from .pointt import Resource
from .rrc_contract_energy import (
    CURRENCY,
    CURRENCY_POLICY,
    DAY_AVERAGE,
    EXPORT_COEFFICIENT,
    EXPORT_STATUS,
    MONTH_AVERAGE,
    NIGHT_ENABLE,
    NIGHT_ENABLE_POLICY,
    NIGHT_END,
    NIGHT_START,
    NIGHT_TIME_POLICY,
    OFFSET,
    currency_options,
    decode_currency,
    minute_of_day,
    night_switch_values,
)
from .rrc_platforms import Tracker
from .write_policies import ControlContext, EnumWritePolicy, NumberWritePolicy
from .writes import assess_control

type SensorKind = Literal["energy", "percent", "currency", "text", "number"]
# The longest text shown of a status (R-13).
_MAX_TEXT: Final = 32

# The energy units of the electricity values, in any case; none means kWh.
_ENERGY_UNITS: Final[Mapping[str, str]] = MappingProxyType(
    {
        "wh": UnitOfEnergy.WATT_HOUR,
        "kwh": UnitOfEnergy.KILO_WATT_HOUR,
        "mwh": UnitOfEnergy.MEGA_WATT_HOUR,
    }
)


def _key(path: str) -> str:
    return path.strip("/").replace("/", ":")


def _usable(resource: Resource) -> bool:
    """P41: a path the controller reports unavailable or unused gets no
    entity and no state."""
    metadata = resource.metadata
    return (
        metadata.availability_flags_valid
        and metadata.available is not False
        and metadata.used is not False
    )


def energy_unit(resource: Resource) -> str | None:
    """The unit of an electricity value: as reported, kWh without one, None
    for a unit that is no energy unit."""
    unit = resource.metadata.unit
    if unit is None or not unit.strip():
        return UnitOfEnergy.KILO_WATT_HOUR
    return _ENERGY_UNITS.get(unit.strip().casefold())


# ----------------------------------------------------------------- sensors
@dataclass(frozen=True, kw_only=True)
class EnergySensorDescription(SensorEntityDescription):
    """One read-only value of the energy view."""

    resource_path: str
    kind: SensorKind


def _electricity(path: str, key: str) -> EnergySensorDescription:
    return EnergySensorDescription(
        key=f"{_key(path)}:sensor",
        translation_key=key,
        resource_path=path,
        kind="energy",
        device_class=SensorDeviceClass.ENERGY,
        # A rolling value, no counter: no state class (Home Assistant allows
        # none of the others for energy).
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        # X96: household values of a few kWh need one decimal (7.4, not 7).
        suggested_display_precision=1,
        icon=rrc_contracts.icon(path),
        entity_registry_enabled_default=False,
    )


SENSORS: Final[tuple[EnergySensorDescription, ...]] = (
    _electricity(DAY_AVERAGE, "rrc_energy_electricity_last_24h"),
    _electricity(MONTH_AVERAGE, "rrc_energy_electricity_daily_average_30d"),
    # P14.7: the factor the boiler values are imported with.
    EnergySensorDescription(
        key=f"{_key(OFFSET)}:sensor",
        translation_key="rrc_energy_correction_factor",
        resource_path=OFFSET,
        kind="percent",
        native_unit_of_measurement=PERCENTAGE,
        state_class=SensorStateClass.MEASUREMENT,
        icon=rrc_contracts.icon(OFFSET),
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
    ),
    EnergySensorDescription(
        key=f"{_key(CURRENCY)}:sensor",
        translation_key="rrc_energy_currency",
        resource_path=CURRENCY,
        kind="currency",
        icon=rrc_contracts.icon(CURRENCY),
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
    ),
    # R-13: the EcoDesign export status as reported and its coefficient, a
    # plain number without a guessed unit or class; read only, disabled.
    EnergySensorDescription(
        key=f"{_key(EXPORT_STATUS)}:sensor",
        translation_key="rrc_energy_export_status",
        resource_path=EXPORT_STATUS,
        kind="text",
        icon=rrc_contracts.icon(EXPORT_STATUS),
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
    ),
    EnergySensorDescription(
        key=f"{_key(EXPORT_COEFFICIENT)}:sensor",
        translation_key="rrc_energy_export_coefficient",
        resource_path=EXPORT_COEFFICIENT,
        kind="number",
        icon=rrc_contracts.icon(EXPORT_COEFFICIENT),
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
    ),
)


def sensor_value(
    description: EnergySensorDescription, resource: Resource
) -> float | str | None:
    """The state of a sensor for one reading; None for another shape."""
    if not _usable(resource) or not resource.has_value:
        return None
    if description.kind == "currency":
        return decode_currency(resource.value)
    if description.kind == "text":
        value = resource.value
        if not isinstance(value, str) or not value.strip().isprintable():
            return None
        return value.strip()[:_MAX_TEXT] or None
    number = _number(resource.value)
    if number is None or (description.kind == "energy" and not energy_unit(resource)):
        return None
    if description.kind == "percent" and number == 0:
        # No factor set: the boiler values are imported with 100 %, as on
        # the controller's own energy view (``applied_offset``).
        return 100.0
    return number


def build_sensors(
    resources: Mapping[str, Resource], _context: ControlContext
) -> tuple[EnergySensorDescription, ...]:
    """The sensors whose path was read with a usable value."""
    return tuple(
        description
        for description in SENSORS
        if (resource := resources.get(description.resource_path)) is not None
        and sensor_value(description, resource) is not None
    )


class RrcEnergySensor(
    CoordinatorEntity[BoschBuderusDataUpdateCoordinator], SensorEntity
):
    """A value of the energy view; unavailable while it has no usable one."""

    _attr_has_entity_name = True
    entity_description: EnergySensorDescription

    def __init__(
        self,
        coordinator: BoschBuderusDataUpdateCoordinator,
        description: EnergySensorDescription,
    ) -> None:
        super().__init__(coordinator)
        self.entity_description = description
        self.resource_path = description.resource_path
        self._attr_unique_id = f"{coordinator.gateway.gateway_id}:{description.key}"

    def _resource(self) -> Resource | None:
        snapshot = self.coordinator.display_snapshot(self.resource_path)
        if snapshot is None or not snapshot.available:
            return None
        return snapshot.resource

    @property
    def available(self) -> bool:
        return self.native_value is not None

    @property
    def native_value(self) -> float | str | None:
        resource = self._resource()
        if resource is None:
            return None
        return sensor_value(self.entity_description, resource)

    @property
    def native_unit_of_measurement(self) -> str | None:
        resource = self._resource()
        if self.entity_description.kind == "energy" and resource is not None:
            return energy_unit(resource) or super().native_unit_of_measurement
        return super().native_unit_of_measurement

    @property
    def device_info(self) -> DeviceInfo:
        return device_info_for_resource(self.coordinator, self.resource_path)


# ---------------------------------------------------------------- controls
class _EnergyControl(CoordinatorEntity[BoschBuderusDataUpdateCoordinator]):
    """A control of the energy view written through its contract policy."""

    _attr_has_entity_name = True
    _policy: EnumWritePolicy | NumberWritePolicy
    resource_path: str

    def __init__(
        self, coordinator: BoschBuderusDataUpdateCoordinator, description: Any
    ) -> None:
        super().__init__(coordinator)
        self.entity_description = description
        self.resource_path = description.resource_path
        label = rrc_contracts.name(self.resource_path, coordinator.hass.config.language)
        assert label is not None  # every path of this module has a contract name
        self._attr_name = control_name(
            coordinator, self.resource_path, label, contract=True
        )
        self._attr_unique_id = (
            f"{coordinator.gateway.gateway_id}:{description.key}:control"
        )

    @property
    def _current(self) -> Resource | None:
        """A fresh reading the policy still accepts (S1, S3, S11)."""
        snapshot = held_snapshot(self.coordinator, self.resource_path)
        if (
            snapshot is None
            or not snapshot.available
            or snapshot.freshness is not Freshness.FRESH
        ):
            return None
        assessment = assess_control(
            snapshot.resource, self.coordinator.control_context()
        )
        if not assessment.eligible or assessment.policy is not self._policy:
            return None
        return snapshot.resource

    def _offered(self, resource: Resource) -> bool:
        return True

    @property
    def available(self) -> bool:
        resource = self._current
        return (
            cloud_usable(self.coordinator)
            and resource is not None
            and self._offered(resource)
        )

    @property
    def device_info(self) -> DeviceInfo:
        return device_info_for_resource(self.coordinator, self.resource_path)


def _options(resource: Resource, context: ControlContext) -> tuple[str, ...]:
    return assess_control(resource, context).options


def _eligible(
    resource: Resource | None,
    context: ControlContext,
    policy: EnumWritePolicy | NumberWritePolicy,
) -> bool:
    if resource is None:
        return False
    assessment = assess_control(resource, context)
    return assessment.eligible and assessment.policy is policy


# -------------------------------------------------------------- currency
@dataclass(frozen=True, kw_only=True)
class EnergySelectDescription(SelectEntityDescription):
    resource_path: str


def build_currency(
    resources: Mapping[str, Resource], context: ControlContext
) -> tuple[EnergySelectDescription, ...]:
    """The currency selection, only with at least two listed currencies
    that decode to plain text."""
    resource = resources.get(CURRENCY)
    if (
        resource is None
        or not _eligible(resource, context, CURRENCY_POLICY)
        or len(currency_options(_options(resource, context))) < 2
    ):
        return ()
    return (
        EnergySelectDescription(
            key=_key(CURRENCY),
            resource_path=CURRENCY,
            translation_key=rrc_contracts.entity_key(CURRENCY, Platform.SELECT.value),
            icon=rrc_contracts.icon(CURRENCY),
            entity_category=EntityCategory.CONFIG,
            entity_registry_enabled_default=CURRENCY_POLICY.enabled_by_default,
        ),
    )


class RrcCurrencySelect(_EnergyControl, SelectEntity):
    """The currency of the energy view, shown decoded, written as listed."""

    _policy = CURRENCY_POLICY

    def _choices(self) -> dict[str, str]:
        resource = self._current
        if resource is None:
            return {}
        return currency_options(_options(resource, self.coordinator.control_context()))

    def _offered(self, resource: Resource) -> bool:
        return len(self._choices()) >= 2

    @property
    def options(self) -> list[str]:
        return list(self._choices())

    @property
    def current_option(self) -> str | None:
        resource = self._current
        if resource is None or not resource.has_value:
            return None
        text = decode_currency(resource.value)
        return text if text is not None and text in self._choices() else None

    async def async_select_option(self, option: str) -> None:
        raw = self._choices().get(option)
        if raw is None:
            raise ServiceValidationError(
                translation_domain=DOMAIN, translation_key="select_option_unavailable"
            )
        await async_set_control(self.coordinator, CURRENCY, raw, CURRENCY_POLICY)


# ---------------------------------------------------------- night tariff
@dataclass(frozen=True, kw_only=True)
class EnergySwitchDescription(SwitchEntityDescription):
    resource_path: str


def build_night_switch(
    resources: Mapping[str, Resource], context: ControlContext
) -> tuple[EnergySwitchDescription, ...]:
    """The night tariff switch, only with exactly two listed values that
    read on/off or true/false."""
    resource = resources.get(NIGHT_ENABLE)
    if (
        resource is None
        or not _eligible(resource, context, NIGHT_ENABLE_POLICY)
        or night_switch_values(_options(resource, context)) is None
    ):
        return ()
    return (
        EnergySwitchDescription(
            key=_key(NIGHT_ENABLE),
            resource_path=NIGHT_ENABLE,
            translation_key=rrc_contracts.entity_key(
                NIGHT_ENABLE, Platform.SWITCH.value
            ),
            icon=rrc_contracts.icon(NIGHT_ENABLE),
            entity_category=EntityCategory.CONFIG,
            entity_registry_enabled_default=NIGHT_ENABLE_POLICY.enabled_by_default,
        ),
    )


class RrcNightTariffSwitch(_EnergyControl, SwitchEntity):
    """The night electricity tariff, on or off."""

    _policy = NIGHT_ENABLE_POLICY

    def _values(self) -> tuple[str, str] | None:
        resource = self._current
        if resource is None:
            return None
        return night_switch_values(
            _options(resource, self.coordinator.control_context())
        )

    def _offered(self, resource: Resource) -> bool:
        return self._values() is not None

    @property
    def is_on(self) -> bool | None:
        resource, values = self._current, self._values()
        if resource is None or values is None or not isinstance(resource.value, str):
            return None
        if resource.value == values[0]:
            return True
        return False if resource.value == values[1] else None

    async def _set(self, on: bool) -> None:
        values = self._values()
        if values is None:
            raise ServiceValidationError(
                translation_domain=DOMAIN, translation_key="write_validation_failed"
            )
        await async_set_control(
            self.coordinator,
            NIGHT_ENABLE,
            values[0] if on else values[1],
            NIGHT_ENABLE_POLICY,
        )

    async def async_turn_on(self, **kwargs: Any) -> None:
        await self._set(True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self._set(False)


@dataclass(frozen=True, kw_only=True)
class EnergyTimeDescription(TimeEntityDescription):
    resource_path: str


def build_night_times(
    resources: Mapping[str, Resource], context: ControlContext
) -> tuple[EnergyTimeDescription, ...]:
    """The start and end of the night tariff, only as whole minutes."""
    return tuple(
        EnergyTimeDescription(
            key=_key(path),
            resource_path=path,
            translation_key=rrc_contracts.entity_key(path, Platform.TIME.value),
            icon=rrc_contracts.icon(path),
            entity_category=EntityCategory.CONFIG,
            entity_registry_enabled_default=NIGHT_TIME_POLICY.enabled_by_default,
        )
        for path in (NIGHT_START, NIGHT_END)
        if _eligible(resources.get(path), context, NIGHT_TIME_POLICY)
    )


class RrcNightTariffTime(_EnergyControl, TimeEntity):
    """The start or end of the night tariff (minutes after midnight)."""

    _policy = NIGHT_TIME_POLICY

    @property
    def native_value(self) -> time | None:
        resource = self._current
        if resource is None or not resource.has_value:
            return None
        minute = minute_of_day(resource.value)
        return time(minute // 60, minute % 60) if minute is not None else None

    async def async_set_value(self, value: time) -> None:
        if value.second or value.microsecond or value.tzinfo is not None:
            raise ServiceValidationError(
                translation_domain=DOMAIN, translation_key="write_validation_failed"
            )
        minute = value.hour * 60 + value.minute
        resource = self._current
        if resource is not None:
            # S4: a time off the step would be refused anyway; say why.
            step = assess_control(resource, self.coordinator.control_context()).ui_step
            ticks = (minute - (resource.metadata.minimum or 0.0)) / step if step else 0
            if not math.isclose(ticks, round(ticks), abs_tol=1e-7):
                raise ServiceValidationError(
                    translation_domain=DOMAIN,
                    translation_key="rrc_time_of_day_step",
                    translation_placeholders={"step": f"{step:g}"},
                )
        await async_set_control(
            self.coordinator, self.resource_path, minute, NIGHT_TIME_POLICY
        )


# ---------------------------------------------------------------- trackers
def _track_sensors(
    entry: DiscoveryLifecycle,
    coordinator: BoschBuderusDataUpdateCoordinator,
    add: AddConfigEntryEntitiesCallback,
) -> None:
    track_rrc_entities(entry, coordinator, add, build_sensors, RrcEnergySensor)


def _track_selects(
    entry: DiscoveryLifecycle,
    coordinator: BoschBuderusDataUpdateCoordinator,
    add: AddConfigEntryEntitiesCallback,
) -> None:
    track_rrc_entities(entry, coordinator, add, build_currency, RrcCurrencySelect)


def _track_switches(
    entry: DiscoveryLifecycle,
    coordinator: BoschBuderusDataUpdateCoordinator,
    add: AddConfigEntryEntitiesCallback,
) -> None:
    track_rrc_entities(
        entry, coordinator, add, build_night_switch, RrcNightTariffSwitch
    )


def _track_times(
    entry: DiscoveryLifecycle,
    coordinator: BoschBuderusDataUpdateCoordinator,
    add: AddConfigEntryEntitiesCallback,
) -> None:
    track_rrc_entities(entry, coordinator, add, build_night_times, RrcNightTariffTime)


TRACKERS: Mapping[Platform, Tracker] = MappingProxyType(
    {
        Platform.SENSOR: _track_sensors,
        Platform.SELECT: _track_selects,
        Platform.SWITCH: _track_switches,
        Platform.TIME: _track_times,
    }
)
