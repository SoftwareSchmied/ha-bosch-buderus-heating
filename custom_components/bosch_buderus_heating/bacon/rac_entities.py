"""Timers and lifetime energy of the additional-cloud air conditioners."""

from __future__ import annotations

import logging
import math
from datetime import timedelta
from typing import Any

from homeassistant.components.number import (
    NumberDeviceClass,
    NumberEntity,
    NumberMode,
)
from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorStateClass,
)
from homeassistant.components.switch import SwitchEntity
from homeassistant.const import (
    EntityCategory,
    UnitOfEnergy,
    UnitOfFrequency,
    UnitOfPower,
    UnitOfTemperature,
    UnitOfTime,
)
from homeassistant.core import async_get_hass, callback
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.event import async_track_time_interval
from homeassistant.util import dt as dt_util

from ..const import DOMAIN
from ..platform_scope import DiscoveryLifecycle
from . import rac, rac_energy, rac_features, rac_live, rac_timers
from .access import BaconAccess
from .entity import BaconEntity
from .models import BaconError, Device, device_key

_LOGGER = logging.getLogger(__package__)


def _invalid_command() -> ServiceValidationError:
    return ServiceValidationError(
        translation_domain=DOMAIN, translation_key="bacon_unsupported_command"
    )


class BaconRacTimer(BaconEntity, NumberEntity):
    """Minutes until the unit switches on or off; 0 stops the timer."""

    _attr_mode = NumberMode.BOX
    _attr_device_class = NumberDeviceClass.DURATION
    _attr_native_unit_of_measurement = UnitOfTime.MINUTES
    _attr_native_min_value = 0
    _attr_native_max_value = rac_timers.MAX_MINUTES
    _attr_native_step = 1

    def __init__(self, account: BaconAccess, serial: str, which: str) -> None:
        super().__init__(account, serial, "rac_timer_" + which)
        self.field = rac_timers.FIELDS[which]
        self._attr_translation_key = "bacon_rac_timer_" + which

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        # The remaining time runs down without a message from the device.
        self.async_on_remove(
            async_track_time_interval(
                self.hass, self._tick, timedelta(seconds=rac_timers.STEP_SECONDS)
            )
        )

    @callback
    def _tick(self, _now: object) -> None:
        self.async_write_ha_state()

    @property
    def controls_current(self) -> bool:
        return (
            rac.supported(self.device) and self.metadata_current and self.state_current
        )

    @property
    def available(self) -> bool:
        return self.controls_current and rac_timers.declared(self.device, self.field)

    @property
    def native_value(self) -> int | None:
        return (
            rac_timers.remaining_minutes(self.device, self.field)
            if self.available
            else None
        )

    async def async_set_native_value(self, value: float) -> None:
        model = self.device.model
        if (
            model is None
            or type(value) not in (int, float)
            or not math.isfinite(value)
            or value != int(value)
            or not 0 <= value <= rac_timers.MAX_MINUTES
            or not self.available
        ):
            raise _invalid_command()
        minutes = int(value)
        # One time for the whole write, so the check and the command agree.
        at = rac_timers.now()
        desired = {
            self.field: rac_timers.target_time(minutes, at) if minutes else 0,
        }

        def validate(device: Device, patch: dict[str, Any]) -> bool:
            return self.controls_current and rac_timers.command_valid(
                device, patch, model, at
            )

        if not validate(self.device, desired):
            raise _invalid_command()
        try:
            await self.account.write_state(self.serial, desired, validate)
        except BaconError as err:
            raise HomeAssistantError(
                translation_domain=DOMAIN, translation_key="bacon_command_failed"
            ) from err


class BaconRacEnergy(BaconEntity, SensorEntity):
    """A lifetime total in kWh.

    P21.4: state class total, not total_increasing: that the total never
    falls is not established, so a lower value counts as a correction.
    """

    _attr_device_class = SensorDeviceClass.ENERGY
    _attr_state_class = SensorStateClass.TOTAL
    _attr_native_unit_of_measurement = UnitOfEnergy.KILO_WATT_HOUR
    _attr_suggested_display_precision = 1
    _attr_entity_registry_enabled_default = False

    def __init__(self, account: BaconAccess, serial: str, key: str) -> None:
        super().__init__(account, serial, "rac_energy_" + key)
        self.key = key
        self._attr_translation_key = "bacon_rac_energy_" + key
        self.totals = rac_energy.feed(account, serial)

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()

        def start(coroutine: Any) -> Any:
            return self.hass.async_create_background_task(
                coroutine, "home_comfort_rac_energy"
            )

        def log(category: str) -> None:
            _LOGGER.info(
                "The history service does not offer the air conditioner "
                "energy totals (%s); they stay unavailable",
                category,
            )

        self.async_on_remove(
            self.totals.subscribe(self.async_write_ha_state, start, log)
        )

    @property
    def available(self) -> bool:
        return rac.supported(self.device) and self.native_value is not None

    @property
    def native_value(self) -> float | None:
        return self.totals.current(self.key) if rac.supported(self.device) else None


FEATURE_PREFIX = "rac_feature_"


class BaconRacFeature(BaconEntity, SwitchEntity):
    """One comfort function of the unit (P21.2).

    X67: a known function is enabled by default; one the integration does
    not know (named after its field) stays disabled.

    The switch shows the reported state also while the unit declares the
    function read-only (switched off, or just switched on); a change is then
    refused with a message instead of being sent. Without a reported state
    the switch is unavailable but stays registered.
    """

    def __init__(self, account: BaconAccess, serial: str, field: str) -> None:
        super().__init__(account, serial, FEATURE_PREFIX + field)
        self.field = field
        if (key := rac_features.KNOWN.get(field)) is not None:
            self._attr_translation_key = "bacon_rac_" + key
        else:
            self._attr_name = rac_features.name(field)
        self._attr_entity_registry_enabled_default = key is not None
        if field in rac_features.SETTINGS:
            self._attr_entity_category = EntityCategory.CONFIG

    @property
    def available(self) -> bool:
        return (
            rac.supported(self.device)
            and self.metadata_current
            and self.state_current
            and rac_features.value(self.device, self.field) is not None
        )

    @property
    def is_on(self) -> bool | None:
        return rac_features.value(self.device, self.field) if self.available else None

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        if not self.available:
            return None
        return {"writable": rac_features.changeable(self.device, self.field)}

    async def async_turn_on(self, **kwargs: Any) -> None:
        await self._write(True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self._write(False)

    async def _write(self, wanted: bool) -> None:
        model = self.device.model
        if model is None or not self.available:
            raise _invalid_command()
        if not rac_features.changeable(self.device, self.field):
            # Never sent while read-only: the unit would drop it silently.
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="bacon_rac_feature_read_only",
            )

        def validate(device: Device, patch: dict[str, Any]) -> bool:
            return self.available and rac_features.command_valid(device, patch, model)

        try:
            await self.account.write_state(self.serial, {self.field: wanted}, validate)
        except BaconError as err:
            raise HomeAssistantError(
                translation_domain=DOMAIN, translation_key="bacon_command_failed"
            ) from err


def _registered_features(account: BaconAccess, serial: str) -> set[str]:
    """Functions of this unit that had a switch before (P21.2)."""
    subject = account.client.subject
    if subject is None:
        return set()
    prefix = device_key(subject, serial) + ":" + FEATURE_PREFIX
    registry = er.async_get(async_get_hass())
    return {
        field
        for entity in registry.entities.values()
        if entity.platform == DOMAIN
        and entity.domain == "switch"
        and entity.unique_id.startswith(prefix)
        and rac_features.is_feature(field := entity.unique_id.removeprefix(prefix))
    }


def track_features(
    entry: DiscoveryLifecycle,
    account: BaconAccess,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """A switch per function the unit declared writable, kept once created."""
    seen: set[tuple[str, str]] = set()
    restored: set[str] = set()

    @callback
    def discover() -> None:
        additions: list[BaconEntity] = []
        for serial, device in account.devices.items():
            if not rac.supported(device) or account.client.subject is None:
                continue
            fields: set[str] = set()
            if serial not in restored:
                restored.add(serial)
                fields |= _registered_features(account, serial)
            if device.metadata_generation == account.generation:
                fields.update(rac_features.offered(device))
            for field in sorted(fields):
                if (serial, field) not in seen:
                    seen.add((serial, field))
                    additions.append(BaconRacFeature(account, serial, field))
        if additions:
            async_add_entities(additions)

    entry.async_on_unload(account.add_listener(discover))
    discover()


_LIVE_KINDS: dict[str, tuple[SensorDeviceClass, str]] = {
    "power": (SensorDeviceClass.POWER, UnitOfPower.WATT),
    "outdoor_temperature": (SensorDeviceClass.TEMPERATURE, UnitOfTemperature.CELSIUS),
    "compressor_frequency": (SensorDeviceClass.FREQUENCY, UnitOfFrequency.HERTZ),
}


class BaconRacLive(BaconEntity, SensorEntity):
    """P21.4: a value of the newest extended record, with its time."""

    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_entity_registry_enabled_default = False

    def __init__(self, account: BaconAccess, serial: str, key: str) -> None:
        super().__init__(account, serial, "rac_live_" + key)
        self.key = key
        self._attr_translation_key = "bacon_rac_live_" + key
        self._attr_device_class, self._attr_native_unit_of_measurement = _LIVE_KINDS[
            key
        ]
        self.records = rac_live.feed(account, serial)

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()

        def start(coroutine: Any) -> Any:
            return self.hass.async_create_background_task(
                coroutine, "home_comfort_rac_live"
            )

        def log(category: str) -> None:
            _LOGGER.info(
                "The history service does not offer the air conditioner "
                "live values (%s); they stay unavailable",
                category,
            )

        self.async_on_remove(
            self.records.subscribe(self.async_write_ha_state, start, log)
        )

    @property
    def available(self) -> bool:
        return self.native_value is not None

    @property
    def native_value(self) -> float | None:
        if not rac.supported(self.device) or self.records.current(self.key) is None:
            return None
        return rac_live.current(self.records.values, self.key)

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        if self.native_value is None:
            return None
        stamp = self.records.values[rac_live.MEASURED_AT]
        return {"measured_at": dt_util.utc_from_timestamp(stamp).isoformat()}


def track_entities(
    entry: DiscoveryLifecycle,
    account: BaconAccess,
    async_add_entities: AddConfigEntryEntitiesCallback,
    platform: str,
) -> None:
    seen: set[tuple[str, str]] = set()

    @callback
    def discover() -> None:
        additions: list[BaconEntity] = []
        for serial, device in account.devices.items():
            if not rac.supported(device):
                continue
            # X97: an entity is built only once, never on every message.
            if platform == "sensor":
                for key in rac_energy.TOTALS:
                    if (serial, key) not in seen:
                        seen.add((serial, key))
                        additions.append(BaconRacEnergy(account, serial, key))
                for key in rac_live.VALUES:
                    if (serial, "live_" + key) not in seen:
                        seen.add((serial, "live_" + key))
                        additions.append(BaconRacLive(account, serial, key))
            elif device.metadata_generation == account.generation:
                for which, field in rac_timers.FIELDS.items():
                    if (serial, which) not in seen and rac_timers.declared(
                        device, field
                    ):
                        seen.add((serial, which))
                        additions.append(BaconRacTimer(account, serial, which))
        if additions:
            async_add_entities(additions)

    entry.async_on_unload(account.add_listener(discover))
    discover()
