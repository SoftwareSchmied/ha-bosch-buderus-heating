"""Entities of the additional-cloud water softeners (P18.2, R-26, R-27)."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
)
from homeassistant.components.button import ButtonEntity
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
from homeassistant.const import EntityCategory, UnitOfTime
from homeassistant.core import callback
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from ..const import DOMAIN
from ..platform_scope import DiscoveryLifecycle
from ..state_twins import StateTwinName
from . import softener
from .access import BaconAccess
from .entity import BaconEntity
from .models import BaconError, Device

# Device class of a reading whose unit is a known spelling.
_DEVICE_CLASSES = {
    "available_water": SensorDeviceClass.VOLUME_STORAGE,
    "water_flow": SensorDeviceClass.VOLUME_FLOW_RATE,
    "total_water_consumption": SensorDeviceClass.WATER,
    "days_until_regeneration": SensorDeviceClass.DURATION,
    "single_regeneration_days": SensorDeviceClass.DURATION,
}
# A measurement. X97: the total water use is a total (``total``, as the
# energy totals of the air conditioners): a lower value counts as a correction,
# never as a new start, because how it resets is not known.
_MEASUREMENTS = frozenset(
    {
        "salt_level",
        "available_water",
        "water_flow",
        "days_until_regeneration",
        "regeneration_progress",
    }
)


class SoftenerEntity(BaconEntity):
    def __init__(self, account: BaconAccess, serial: str, key: str) -> None:
        super().__init__(account, serial, "softener_" + key)
        self.key = key
        self._attr_translation_key = "bacon_softener_" + key
        if key in softener.DIAGNOSTIC:
            self._attr_entity_category = EntityCategory.DIAGNOSTIC

    def _current(self, section: str) -> bool:
        return (
            softener.family(self.device) is not None
            and self.metadata_current
            and (self.sensor_current if section == "sensor" else self.state_current)
        )


# K-E3: a reading next to the control of the same value says "(state)":
# (platform, reading key) -> the key of its control.
TWIN_CONTROLS: dict[tuple[str, str], str] = {
    ("binary_sensor", "holiday"): "holiday_mode",
    ("sensor", "salt_alarm_level"): "salt_alarm_threshold",
}


class _Twins:
    """The readings and controls of one account handed to Home Assistant."""

    def __init__(self) -> None:
        self.controls: set[tuple[str, str]] = set()
        self.readings: dict[tuple[str, str], tuple[str, StateTwinName]] = {}


def _twins(account: BaconAccess) -> _Twins:
    twins = getattr(account, "_softener_twins", None)
    if not isinstance(twins, _Twins):
        twins = _Twins()
        account._softener_twins = twins  # type: ignore[attr-defined]
    return twins


@callback
def _note_reading(account: BaconAccess, platform: str, entity: SoftenerEntity) -> None:
    control = TWIN_CONTROLS.get((platform, entity.key))
    if control is None or not isinstance(entity, StateTwinName):
        return
    twins = _twins(account)
    pair = (entity.serial, control)
    twins.readings[pair] = (platform, entity)
    if pair in twins.controls or softener.control_available(
        entity.device, CONTROL_FIELDS[control]
    ):
        # Its control exists or comes with the same report: named so before
        # Home Assistant adds it (no second state write).
        entity.mark_state_twin(platform)


@callback
def _note_control(account: BaconAccess, entity: SoftenerEntity) -> None:
    twins = _twins(account)
    pair = (entity.serial, entity.key)
    twins.controls.add(pair)
    if (found := twins.readings.get(pair)) is not None:
        platform, reading = found
        reading.mark_state_twin(platform)


class BaconSoftenerSensor(SoftenerEntity, StateTwinName, SensorEntity):
    def __init__(self, account: BaconAccess, serial: str, key: str) -> None:
        super().__init__(account, serial, key)
        self.field = softener.SENSORS[key]
        if key in _MEASUREMENTS:
            self._attr_state_class = SensorStateClass.MEASUREMENT
        elif key == "total_water_consumption":
            self._attr_state_class = SensorStateClass.TOTAL
        if key == "regeneration_enabled":
            # R-27: the value as sent, disabled; the binary sensor of the same
            # field shows whether a regeneration is running.
            self._attr_entity_registry_enabled_default = False

    @property
    def available(self) -> bool:
        return self._current(self.field.section)

    @property
    def _reading(self) -> tuple[Any, str | None] | None:
        return softener.reading(self.device, self.key) if self.available else None

    @property
    def device_class(self) -> SensorDeviceClass | None:
        kind = self.field.kind
        if kind == "phase":
            return SensorDeviceClass.ENUM
        if kind == "timestamp":
            return SensorDeviceClass.TIMESTAMP
        if self.key not in _DEVICE_CLASSES:
            return None
        meta = softener.metadata(self.device, self.field.section, self.field.wire)
        unit = softener.unit_of(meta) if meta is not None else None
        known = softener.known_unit(kind, unit)
        return _DEVICE_CLASSES[self.key] if known is not None else None

    @property
    def options(self) -> list[str] | None:
        if self.field.kind != "phase":
            return None
        return softener.phase_options(self.device)

    @property
    def native_unit_of_measurement(self) -> str | None:
        kind = self.field.kind
        if kind == "percent":
            return "%"
        if kind in ("phase", "timestamp", "raw"):
            return None
        meta = softener.metadata(self.device, self.field.section, self.field.wire)
        unit = softener.unit_of(meta) if meta is not None else None
        return softener.known_unit(kind, unit) or unit

    @property
    def native_value(self) -> str | int | float | datetime | None:
        result = self._reading
        return result[0] if result is not None else None


class BaconSoftenerBinarySensor(SoftenerEntity, StateTwinName, BinarySensorEntity):
    def __init__(self, account: BaconAccess, serial: str, key: str) -> None:
        super().__init__(account, serial, key)
        if key == "low_salt":
            self._attr_device_class = BinarySensorDeviceClass.PROBLEM
        elif key == "regeneration_enabled":
            # R-27: a running regeneration, shown like the app's status.
            self._attr_device_class = BinarySensorDeviceClass.RUNNING
            self._attr_entity_category = None

    @property
    def available(self) -> bool:
        if self.key == "low_salt":
            # The salt level is measured, the threshold is reported state.
            return self._current("sensor") and self.state_current
        return self._current("state")

    @property
    def is_on(self) -> bool | None:
        if not self.available:
            return None
        if self.key == "low_salt":
            return softener.low_salt(self.device)
        return softener.flag(self.device, self.key)


def invalid_command() -> ServiceValidationError:
    return ServiceValidationError(
        translation_domain=DOMAIN, translation_key="bacon_unsupported_command"
    )


# The field of each control.
CONTROL_FIELDS: dict[str, str] = {
    "holiday_mode": softener.HOLIDAY,
    **softener.NUMBERS,
    "forced_regeneration": softener.FORCED_REGENERATION,
}


class SoftenerControl(SoftenerEntity):
    """R-26: one field, sent alone from fresh state and confirmed by the
    unit's report; an unconfirmed command is not sent again."""

    _attr_entity_category = EntityCategory.CONFIG

    def __init__(self, account: BaconAccess, serial: str, key: str) -> None:
        super().__init__(account, serial, key)
        self.field = CONTROL_FIELDS[key]

    @property
    def available(self) -> bool:
        return self._current("state") and softener.control_available(
            self.device, self.field
        )

    async def write(self, value: object) -> None:
        model = self.device.model
        desired = {self.field: value}
        if model is None or not self.available:
            raise invalid_command()
        if softener.regeneration_running(self.device) is True and self.field in (
            softener.HOLIDAY,
            softener.FORCED_REGENERATION,
        ):
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="bacon_softener_regeneration_running",
            )

        def validate(device: Device, patch: dict[str, Any]) -> bool:
            return self.available and softener.command_valid(device, patch, model)

        if not validate(self.device, desired):
            raise invalid_command()
        try:
            await self.account.write_state(self.serial, desired, validate)
        except BaconError as err:
            raise HomeAssistantError(
                translation_domain=DOMAIN, translation_key="bacon_command_failed"
            ) from err


class BaconSoftenerHoliday(SoftenerControl, SwitchEntity):
    """Holiday mode on or off."""

    @property
    def is_on(self) -> bool | None:
        if not self.available or self.device.state is None:
            return None
        value = self.device.state.reported.get(self.field)
        return value if type(value) is bool else None

    async def async_turn_on(self, **kwargs: Any) -> None:
        await self.write(True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self.write(False)


class BaconSoftenerNumber(SoftenerControl, NumberEntity):
    """The salt alert threshold or the days until a single regeneration,
    within the limits the unit declares."""

    _attr_mode = NumberMode.BOX

    def __init__(self, account: BaconAccess, serial: str, key: str) -> None:
        super().__init__(account, serial, key)
        if key == "salt_alarm_threshold":
            self._attr_native_unit_of_measurement = "%"
        else:
            self._attr_device_class = NumberDeviceClass.DURATION
            self._attr_native_unit_of_measurement = UnitOfTime.DAYS
            # As on a gateway's water softener: disabled by default.
            self._attr_entity_registry_enabled_default = False

    @property
    def limits(self) -> softener.IntegerRange | None:
        return softener.number_range(self.device, self.field)

    @property
    def native_value(self) -> int | None:
        return (
            softener.number_value(self.device, self.field) if self.available else None
        )

    @property
    def native_min_value(self) -> float:
        return limits.minimum if (limits := self.limits) else 0

    @property
    def native_max_value(self) -> float:
        return limits.maximum if (limits := self.limits) else 0

    @property
    def native_step(self) -> float:
        return limits.step if (limits := self.limits) else 1

    async def async_set_native_value(self, value: float) -> None:
        if type(value) not in (int, float) or value != int(value):
            raise invalid_command()
        await self.write(int(value))


class BaconSoftenerForcedRegeneration(SoftenerControl, ButtonEntity):
    """Starts a regeneration now (``regenerationEnabled`` true); disabled by
    default, as the start on a gateway's water softener."""

    _attr_entity_registry_enabled_default = False

    async def async_press(self) -> None:
        await self.write(True)


# Platform -> key -> entity type of the controls.
CONTROLS: dict[str, dict[str, type[SoftenerControl]]] = {
    "switch": {"holiday_mode": BaconSoftenerHoliday},
    "number": dict.fromkeys(softener.NUMBERS, BaconSoftenerNumber),
    "button": {"forced_regeneration": BaconSoftenerForcedRegeneration},
}


def track_controls(
    entry: DiscoveryLifecycle,
    account: BaconAccess,
    async_add_entities: AddConfigEntryEntitiesCallback,
    platform: str,
) -> None:
    """Add a control once its unit declares the field writable and reports
    its value, without a restart."""
    seen: set[tuple[str, str]] = set()

    @callback
    def discover() -> None:
        additions: list[SoftenerControl] = []
        for serial, device in account.devices.items():
            if (
                softener.family(device) is None
                or not account.available(serial)
                or device.online is not True
                or device.metadata_generation != account.generation
            ):
                continue
            for key, entity_type in CONTROLS[platform].items():
                if (serial, key) in seen or not softener.control_available(
                    device, CONTROL_FIELDS[key]
                ):
                    continue
                seen.add((serial, key))
                control = entity_type(account, serial, key)
                _note_control(account, control)
                additions.append(control)
        if additions:
            async_add_entities(additions)

    entry.async_on_unload(account.add_listener(discover))
    discover()


def track_entities(
    entry: DiscoveryLifecycle,
    account: BaconAccess,
    async_add_entities: AddConfigEntryEntitiesCallback,
    platform: str,
) -> None:
    """Add an entity once its device declares the field, without a restart."""
    seen: set[tuple[str, str]] = set()
    fields = softener.SENSORS if platform == "sensor" else softener.BINARY_SENSORS
    entity_type: type[SoftenerEntity] = (
        BaconSoftenerSensor if platform == "sensor" else BaconSoftenerBinarySensor
    )

    @callback
    def discover() -> None:
        additions = []
        for serial, device in account.devices.items():
            if (
                softener.family(device) is None
                or not account.available(serial)
                or device.online is not True
                or device.metadata_generation != account.generation
            ):
                continue
            for key, field in fields.items():
                if (serial, key) in seen or not softener.declared(device, field):
                    continue
                seen.add((serial, key))
                reading = entity_type(account, serial, key)
                _note_reading(account, platform, reading)
                additions.append(reading)
        if additions:
            async_add_entities(additions)

    entry.async_on_unload(account.add_listener(discover))
    discover()
