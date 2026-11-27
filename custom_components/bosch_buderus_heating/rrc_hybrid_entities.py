"""RRC 2.0 entities of the hybrid low-noise mode (P11.11).

A sensor shows the mode of ``/heatSources/hybrid/lowNoise/shortcut`` with
its duration (enabled: an operating state). Where the controller reports the
structure as writable, a selection starts noise reduction or heat pump off
or ends the mode, and a number holds the duration of the next start (1 to 24
hours); the number sends nothing itself. Both are created disabled. Every
change reads the structure first, sends it once as a whole and reads it
back (``rrc_write.RrcStructWrite``). Expected, untested on a real
installation.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Any, Final
from weakref import WeakKeyDictionary

from homeassistant.components.number import (
    NumberEntityDescription,
    NumberMode,
    RestoreNumber,
)
from homeassistant.components.select import SelectEntity, SelectEntityDescription
from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
)
from homeassistant.const import EntityCategory, Platform, UnitOfTime
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity import EntityDescription
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from . import hybrid_low_noise as low_noise
from .const import DOMAIN
from .control import track_rrc_entities
from .coordinator import BoschBuderusDataUpdateCoordinator, Freshness
from .device import device_info_for_resource
from .held_readings import cloud_usable, held_snapshot
from .platform_scope import DiscoveryLifecycle
from .pointt import PointTError, Resource, refusal_from
from .rrc_event_calendar import async_run_rrc_write
from .rrc_platforms import Tracker
from .writes import ContractRejected, ControlContext

PATH: Final = low_noise.PATH
_SENSOR_KEY: Final = "hybrid_low_noise"
_SELECT_KEY: Final = "hybrid_low_noise_mode"
_NUMBER_KEY: Final = "hybrid_low_noise_duration"
# The duration of the next start per coordinator, set by the number.
_DURATIONS: Final[WeakKeyDictionary[BoschBuderusDataUpdateCoordinator, int]] = (
    WeakKeyDictionary()
)


def build_sensor(
    resources: Mapping[str, Resource], context: ControlContext
) -> tuple[EntityDescription, ...]:
    """The sensor wherever the controller reported the path."""
    if not context.rrc_plant or PATH not in resources:
        return ()
    return (SensorEntityDescription(key=_SENSOR_KEY, translation_key=_SENSOR_KEY),)


def build_controls(
    description: EntityDescription,
) -> Callable[[Mapping[str, Resource], ControlContext], tuple[EntityDescription, ...]]:
    def build(
        resources: Mapping[str, Resource], context: ControlContext
    ) -> tuple[EntityDescription, ...]:
        """A control only for a writable structure of the known shape."""
        if not context.rrc_plant or not low_noise.writable(resources.get(PATH)):
            return ()
        return (description,)

    return build


class _LowNoiseEntity(CoordinatorEntity[BoschBuderusDataUpdateCoordinator]):
    _attr_has_entity_name = True
    _suffix = ""

    def __init__(
        self, coordinator: BoschBuderusDataUpdateCoordinator, description: Any
    ) -> None:
        super().__init__(coordinator)
        self.entity_description = description
        self._attr_unique_id = (
            f"{coordinator.gateway.gateway_id}:heatSources:hybrid:lowNoise:shortcut"
            f"{self._suffix}"
        )

    def _reading(self, *, held: bool = True) -> Resource | None:
        # Over a short cloud blip the last reading stays shown (cloud_hold).
        snapshot = (
            held_snapshot(self.coordinator, PATH)
            if held
            else (self.coordinator.data or {}).get(PATH)
        )
        if (
            snapshot is None
            or not snapshot.available
            or snapshot.freshness is not Freshness.FRESH
        ):
            return None
        return snapshot.resource

    @property
    def _shortcut(self) -> low_noise.Shortcut | None:
        return low_noise.parse(self._reading())

    @property
    def device_info(self) -> DeviceInfo:
        return device_info_for_resource(self.coordinator, PATH)


class HybridLowNoiseSensor(_LowNoiseEntity, SensorEntity):
    """The low-noise mode; unknown for another shape or mode. Its unique ID
    ends with ``:mode``: a generic sensor of the structure may have the
    path's own one."""

    _suffix = ":mode"
    _attr_device_class = SensorDeviceClass.ENUM
    _attr_icon = "mdi:volume-low"

    @property
    def options(self) -> list[str]:
        return list(low_noise.MODES)

    @property
    def available(self) -> bool:
        return cloud_usable(self.coordinator) and self._reading() is not None

    @property
    def native_value(self) -> str | None:
        shortcut = self._shortcut
        return shortcut.state if shortcut is not None else None

    @property
    def extra_state_attributes(self) -> dict[str, object] | None:
        shortcut = self._shortcut
        return {"duration": shortcut.duration} if shortcut is not None else None


class _LowNoiseControl(_LowNoiseEntity):
    _attr_entity_category = EntityCategory.CONFIG
    _attr_entity_registry_enabled_default = False

    @property
    def available(self) -> bool:
        return cloud_usable(self.coordinator) and low_noise.writable(self._reading())


def _duration(coordinator: BoschBuderusDataUpdateCoordinator, shown: Any) -> int:
    """The duration of the next start: the number's value, else the one read
    if it is 1 to 24, else one hour."""
    preset = _DURATIONS.get(coordinator)
    return preset if preset is not None else low_noise.start_duration(shown)


class HybridLowNoiseSelect(_LowNoiseControl, SelectEntity):
    """Starts noise reduction or heat pump off, or ends the mode."""

    _suffix = ":control"
    _attr_icon = "mdi:volume-low"

    @property
    def options(self) -> list[str]:
        return list(low_noise.MODES)

    @property
    def current_option(self) -> str | None:
        shortcut = self._shortcut
        return shortcut.state if shortcut is not None else None

    async def async_select_option(self, option: str) -> None:
        if option not in low_noise.MODES:
            raise ServiceValidationError(
                translation_domain=DOMAIN, translation_key="write_validation_failed"
            )
        duration = _duration(self.coordinator, self._shortcut)
        if option != low_noise.INACTIVE and not low_noise.valid_duration(duration):
            raise ServiceValidationError(
                translation_domain=DOMAIN, translation_key="write_validation_failed"
            )
        await async_set_mode(self.coordinator, option, duration)


async def async_set_mode(
    coordinator: BoschBuderusDataUpdateCoordinator, mode: str, duration: int
) -> bool:
    """Read the structure, send it once as a whole, read it back; whether a
    change was sent. An end keeps the duration just read."""
    gateway_id = coordinator.gateway.gateway_id
    starting = mode != low_noise.INACTIVE
    targets: list[low_noise.Shortcut] = []

    async def operation() -> tuple[Resource, ...]:
        current = await coordinator.client.get_resource(gateway_id, PATH)
        if not low_noise.writable(current):
            raise ContractRejected(low_noise.UNSUPPORTED_SHAPE)
        shortcut = low_noise.parse(current)
        assert shortcut is not None  # checked by writable
        target = low_noise.Shortcut(mode, duration if starting else shortcut.duration)
        if shortcut.shows(target, duration=starting):
            return (current,)  # already so: nothing is sent
        targets.append(target)

        async def preflight() -> low_noise.Shortcut:
            return target

        async def send(prepared: low_noise.Shortcut) -> None:
            await coordinator.client.put_resource_json(
                gateway_id, PATH, prepared.body()
            )

        async def confirm(prepared: low_noise.Shortcut) -> tuple[Resource, ...] | None:
            read = await coordinator.client.get_resource(gateway_id, PATH)
            parsed = low_noise.parse(read)
            return (
                (read,)
                if parsed is not None and parsed.shows(prepared, duration=starting)
                else None
            )

        try:
            return await coordinator.rrc_struct_writes.async_write(
                preflight=preflight,
                send=send,
                confirm=confirm,
                on_sent=lambda: coordinator.note_rrc_write_sent(PATH),
            )
        except PointTError as err:
            if (refused := refusal_from(err)) is not None:
                # P03.3: refused, nothing changed; the message says so.
                raise refused from err
            raise

    def late(resource: Resource) -> bool:
        parsed = low_noise.parse(resource)
        return (
            bool(targets)
            and parsed is not None
            and parsed.shows(targets[0], duration=starting)
        )

    await async_run_rrc_write(coordinator, PATH, operation, late_check=late)
    return bool(targets)


class HybridLowNoiseDurationNumber(_LowNoiseControl, RestoreNumber):
    """The duration of the next start; sends nothing itself."""

    _suffix = ":duration"
    _attr_native_min_value = low_noise.MIN_DURATION
    _attr_native_max_value = low_noise.MAX_DURATION
    _attr_native_step = 1
    _attr_native_unit_of_measurement = UnitOfTime.HOURS
    _attr_mode = NumberMode.BOX
    _attr_icon = "mdi:timer-outline"

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        if (data := await self.async_get_last_number_data()) is not None and (
            data.native_value is not None
            and low_noise.valid_duration(data.native_value)
        ):
            _DURATIONS.setdefault(self.coordinator, int(data.native_value))

    @property
    def native_value(self) -> float | None:
        return float(_duration(self.coordinator, self._shortcut))

    async def async_set_native_value(self, value: float) -> None:
        if not low_noise.valid_duration(value):
            raise ServiceValidationError(
                translation_domain=DOMAIN, translation_key="write_validation_failed"
            )
        _DURATIONS[self.coordinator] = int(value)
        self.async_write_ha_state()


def _tracker(
    build: Callable[[Mapping[str, Resource], ControlContext], tuple[Any, ...]],
    create: Callable[[BoschBuderusDataUpdateCoordinator, Any], Any],
) -> Tracker:
    def track(
        entry: DiscoveryLifecycle,
        coordinator: BoschBuderusDataUpdateCoordinator,
        async_add_entities: AddConfigEntryEntitiesCallback,
    ) -> None:
        track_rrc_entities(entry, coordinator, async_add_entities, build, create)

    return track


TRACKERS: Final[Mapping[Platform, Tracker]] = {
    Platform.SENSOR: _tracker(build_sensor, HybridLowNoiseSensor),
    Platform.SELECT: _tracker(
        build_controls(
            SelectEntityDescription(key=_SELECT_KEY, translation_key=_SELECT_KEY)
        ),
        HybridLowNoiseSelect,
    ),
    Platform.NUMBER: _tracker(
        build_controls(
            NumberEntityDescription(key=_NUMBER_KEY, translation_key=_NUMBER_KEY)
        ),
        HybridLowNoiseDurationNumber,
    ),
}
