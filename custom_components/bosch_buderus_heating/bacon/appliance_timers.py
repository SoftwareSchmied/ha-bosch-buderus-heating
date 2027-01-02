"""L-38: switch-on, switch-off and laundry end times of purifiers and
dehumidifiers.

An air purifier may report ``onTimestamp`` and ``offTimestamp``, a
dehumidifier also ``laundryModeTimestamp`` (the end of the laundry
program): absolute times in whole seconds since 1970, 0 for none, as on the
air conditioners (``rac_timers``). Each declared field is shown as a time.
Where the unit declares a field writable (``ro`` false, a step of 60
seconds or none) a number sets it as the minutes from now, sent as a
minute-aligned time like the air conditioners' timers: 0 clears a switch-on or
switch-off time, the laundry end needs a time ahead. The purifier's entities
start disabled, because its minute timers (``onTimer``, ``offTimer``)
already cover them. Expected, untested on a real device.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any, Final

from homeassistant.components.number import (
    NumberDeviceClass,
    NumberEntity,
    NumberMode,
)
from homeassistant.components.sensor import SensorDeviceClass, SensorEntity
from homeassistant.const import EntityCategory, UnitOfTime
from homeassistant.core import callback
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from ..const import DOMAIN
from ..platform_scope import DiscoveryLifecycle
from . import dry, purifier, rac_timers
from .access import BaconAccess
from .entity import BaconEntity
from .metadata import metadata, writable
from .models import BaconError, Device

ON: Final = "onTimestamp"
OFF: Final = "offTimestamp"
LAUNDRY: Final = "laundryModeTimestamp"
# Family kind -> key -> field.
FIELDS: Final = {
    "purifier": {"switch_on_time": ON, "switch_off_time": OFF},
    "dry": {"switch_on_time": ON, "switch_off_time": OFF, "laundry_end": LAUNDRY},
}
# The number of each time (minutes from now).
NUMBER_KEYS: Final = {
    "switch_on_time": "switch_on_in",
    "switch_off_time": "switch_off_in",
    "laundry_end": "laundry_end_in",
}
MAX_MINUTES: Final = rac_timers.MAX_MINUTES
STEP_SECONDS: Final = rac_timers.STEP_SECONDS
_MAX_ABSOLUTE: Final = 4_102_444_800


def kind(device: Device) -> str | None:
    if purifier.family(device) is not None:
        return "purifier"
    if dry.family(device) is not None:
        return "dry"
    return None


def stored(device: Device, field: str) -> int | None:
    """The reported time; None when absent or not a plausible time."""
    value = device.state.reported.get(field) if device.state else None
    if type(value) is not int or not 0 <= value <= _MAX_ABSOLUTE:
        return None
    return value


def shown(device: Device, field: str) -> datetime | None:
    """The time as a date; 0 (none) is no time."""
    value = stored(device, field)
    return datetime.fromtimestamp(value, UTC) if value else None


def settable(device: Device, field: str) -> bool:
    """Declared writable with a valid value and no step other than a minute."""
    meta = metadata(device, "state", field)
    if not writable(meta) or meta is None or stored(device, field) is None:
        return False
    step = meta.get("step")
    return step is None or (type(step) is int and step == STEP_SECONDS)


def lowest_minutes(field: str) -> int:
    """0 clears a switch-on or switch-off time; the laundry end lies ahead."""
    return 1 if field == LAUNDRY else 0


def command_valid(
    device: Device,
    desired: dict[str, Any],
    expected_model: str,
    at: float | None = None,
) -> bool:
    """One time field, from fresh state: 0 (not for the laundry end) or a
    minute-aligned time within the next day, never the minute of the other
    switching time."""
    name = kind(device)
    if (
        name is None
        or device.model != expected_model
        or device.state is None
        or len(desired) != 1
    ):
        return False
    field, value = next(iter(desired.items()))
    if field not in FIELDS[name].values() or not settable(device, field):
        return False
    if type(value) is not int:
        return False
    if value == 0:
        return field != LAUNDRY
    current = rac_timers.now() if at is None else at
    if not current < value <= current + (MAX_MINUTES + 1) * STEP_SECONDS:
        return False
    if value % STEP_SECONDS:
        return False
    if field == LAUNDRY:
        return True
    other = stored(device, OFF if field == ON else ON)
    return not (
        other is not None
        and other > current
        and other // STEP_SECONDS == value // STEP_SECONDS
    )


def remaining_minutes(device: Device, field: str) -> int | None:
    """Whole minutes until the time (rounded up), 0 without one."""
    value = stored(device, field)
    if value is None:
        return None
    current = rac_timers.now()
    if value <= current:
        return 0
    return min(MAX_MINUTES, -(-(value - int(current)) // STEP_SECONDS))


class TimerEntity(BaconEntity):
    def __init__(self, account: BaconAccess, serial: str, key: str, field: str) -> None:
        name = kind(account.devices[serial]) or "dry"
        super().__init__(account, serial, f"{name}_{key}")
        self.key, self.field = key, field
        self._attr_translation_key = f"bacon_{name}_{key}"
        if name == "purifier":
            self._attr_entity_registry_enabled_default = False

    @property
    def current(self) -> bool:
        return (
            kind(self.device) is not None
            and self.metadata_current
            and self.state_current
        )


class BaconTimerTime(TimerEntity, SensorEntity):
    """The switching time or laundry end the unit reports."""

    _attr_device_class = SensorDeviceClass.TIMESTAMP

    @property
    def available(self) -> bool:
        return self.current and stored(self.device, self.field) is not None

    @property
    def native_value(self) -> datetime | None:
        return shown(self.device, self.field) if self.available else None


class BaconTimerMinutes(TimerEntity, NumberEntity):
    """Minutes from now until the time; sent as an absolute time."""

    _attr_mode = NumberMode.BOX
    _attr_device_class = NumberDeviceClass.DURATION
    _attr_native_unit_of_measurement = UnitOfTime.MINUTES
    _attr_entity_category = EntityCategory.CONFIG
    _attr_native_max_value = MAX_MINUTES
    _attr_native_step = 1

    @property
    def native_min_value(self) -> float:
        return lowest_minutes(self.field)

    @property
    def available(self) -> bool:
        return self.current and settable(self.device, self.field)

    @property
    def native_value(self) -> int | None:
        return remaining_minutes(self.device, self.field) if self.available else None

    async def async_set_native_value(self, value: float) -> None:
        model = self.device.model
        if (
            model is None
            or not self.available
            or type(value) not in (int, float)
            or value != int(value)
            or not lowest_minutes(self.field) <= value <= MAX_MINUTES
        ):
            raise ServiceValidationError(
                translation_domain=DOMAIN, translation_key="bacon_unsupported_command"
            )
        minutes = int(value)
        desired = {self.field: rac_timers.target_time(minutes) if minutes else 0}

        def validate(device: Device, patch: dict[str, Any]) -> bool:
            return self.current and command_valid(device, patch, model)

        if not validate(self.device, desired):
            raise ServiceValidationError(
                translation_domain=DOMAIN, translation_key="bacon_unsupported_command"
            )
        try:
            await self.account.write_state(self.serial, desired, validate)
        except BaconError as err:
            raise HomeAssistantError(
                translation_domain=DOMAIN, translation_key="bacon_command_failed"
            ) from err


def track_timers(
    entry: DiscoveryLifecycle,
    account: BaconAccess,
    async_add_entities: AddConfigEntryEntitiesCallback,
    platform: str,
) -> None:
    """A time once declared; a number once declared writable with a value."""
    seen: set[tuple[str, str]] = set()

    @callback
    def discover() -> None:
        additions: list[TimerEntity] = []
        entity_type: type[TimerEntity]
        for serial, device in account.devices.items():
            name = kind(device)
            if name is None or device.metadata_generation != account.generation:
                continue
            for key, field in FIELDS[name].items():
                if platform == "sensor":
                    entity_key, entity_type = key, BaconTimerTime
                    ready = metadata(device, "state", field) is not None
                else:
                    entity_key, entity_type = NUMBER_KEYS[key], BaconTimerMinutes
                    ready = settable(device, field)
                if ready and (serial, entity_key) not in seen:
                    seen.add((serial, entity_key))
                    additions.append(entity_type(account, serial, entity_key, field))
        if additions:
            async_add_entities(additions)

    entry.async_on_unload(account.add_listener(discover))
    discover()
