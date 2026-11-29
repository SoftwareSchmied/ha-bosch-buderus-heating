"""RRC 2.0 entities: radio device details and settings (W6).

Owned by work package W6. ``rrc_platforms.track`` calls the tracker of each
platform listed in ``TRACKERS`` once per coordinator; see
``docs/dev/rrc-packages.md``.

The child lock and the read-only valve readings are generic entities of the
contract (``rrc_contract_devices``). This module adds what the generic
platforms cannot show: the temperature offset only while the device uses
it, the open window sensitivity as the levels its limits allow, the
valve problem and the valve calibration (P12.1).
Every entity sits on its radio device (E07); the controller's own settings
on the controller. Writes go through the shared write path (metadata
checks, one PUT, read-back); everything is expected, untested on hardware.
"""

from __future__ import annotations

import asyncio
from collections.abc import Mapping
from dataclasses import dataclass
from types import MappingProxyType
from typing import TYPE_CHECKING, Any, Final

from homeassistant.components.binary_sensor import (
    BinarySensorEntity,
    BinarySensorEntityDescription,
)
from homeassistant.components.button import ButtonEntity, ButtonEntityDescription
from homeassistant.components.number import NumberMode
from homeassistant.components.select import SelectEntity, SelectEntityDescription
from homeassistant.const import EntityCategory, Platform, UnitOfTemperature
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from homeassistant.util import dt as dt_util

from . import rrc, rrc_contracts, rrc_devices
from .const import DOMAIN
from .control import async_set_control, track_rrc_entities
from .control_presentation import control_names
from .coordinator import BoschBuderusDataUpdateCoordinator, Freshness
from .device import device_info_for_resource, grouped_entity_name
from .entity_keys import semantic_key as _semantic_key
from .held_readings import cloud_usable, held_snapshot
from .i18n import localize
from .kept_object_id import KeptObjectId
from .number import BoschBuderusNumber, BoschBuderusNumberEntityDescription
from .number_temperature import temperature_device_class
from .platform_scope import DiscoveryLifecycle
from .pointt import (
    PointTError,
    RateLimited,
    RequestTimeout,
    Resource,
    ServiceUnavailable,
    WriteValidationError,
    refusal_from,
)
from .rrc_contract_devices import OFFSET_POLICY, SENSITIVITY_POLICY
from .rrc_device_settings import (
    CALIBRATION_INTERVAL,
    CALIBRATION_READS,
    CALIBRATION_VALUE,
    MIN_SENSITIVITY_OPTIONS,
    OFFSET,
    SENSITIVITY,
    SENSITIVITY_LEVELS,
    STATUS,
    SUBFOLDERS,
    VALVE,
    VALVE_CALIBRATION,
    calibration_step,
    calibration_writable,
    offered,
    resource_sensitivity_options,
    sensitivity_level,
    split,
    valve_states,
    valve_status,
)
from .rrc_event_calendar import async_run_rrc_write
from .rrc_platforms import Tracker
from .rrc_write import never_sent
from .write_window import ensure_send_window
from .writes import ControlContext, assess_control, context_of

if TYPE_CHECKING:
    from homeassistant.components.binary_sensor.const import BinarySensorDeviceClass
else:
    # As in binary_sensor.py: older releases define it in the platform module.
    from homeassistant.components.binary_sensor import BinarySensorDeviceClass


def _listed(devices: Resource | None, path: str) -> bool:
    """The device of a setting path is listed, with a type of that subfolder.

    A device that left the list, or whose type changed under the same ID,
    shows nothing from its former subfolder.
    """
    parts = split(path)
    if parts is None or devices is None:
        return False
    device = rrc_devices.find({rrc.DEVICE_LIST: devices}, parts.device_id)
    return device is not None and SUBFOLDERS.get(device.kind or "") == parts.subfolder


def _displayed_list(coordinator: BoschBuderusDataUpdateCoordinator) -> Resource | None:
    snapshot = coordinator.display_snapshot(rrc.DEVICE_LIST)
    return snapshot.resource if snapshot is not None and snapshot.available else None


def _fresh(
    coordinator: BoschBuderusDataUpdateCoordinator, path: str
) -> Resource | None:
    """The current reading of a setting, as for every control; over a short
    cloud blip the last good one (cloud_hold)."""
    snapshot = held_snapshot(coordinator, path)
    if (
        snapshot is None
        or not snapshot.available
        or snapshot.freshness is not Freshness.FRESH
    ):
        return None
    return snapshot.resource


def _candidates(
    resources: Mapping[str, Resource], leaf: str
) -> list[tuple[str, Resource]]:
    devices = resources.get(rrc.DEVICE_LIST)
    return [
        (path, resource)
        for path, resource in resources.items()
        if (parts := split(path)) is not None
        and parts.leaf == leaf
        and _listed(devices, path)
        and offered(resource)
    ]


def _name(coordinator: BoschBuderusDataUpdateCoordinator, path: str) -> str:
    return rrc_contracts.name(path, coordinator.hass.config.language) or path


# --------------------------------------------------------------- offset


class DeviceOffsetNumber(BoschBuderusNumber):
    """CT-E04: the temperature offset of a radio device or the controller.

    A generic contract number that exists only while the device uses the
    setting; limits and step come from the metadata (S3, S4).
    """

    @property
    def available(self) -> bool:
        resource = _fresh(self.coordinator, self.entity_description.resource_path)
        return (
            super().available
            and resource is not None
            and offered(resource)
            and _listed(
                _displayed_list(self.coordinator),
                self.entity_description.resource_path,
            )
        )


def build_offsets(
    resources: Mapping[str, Resource], context: ControlContext
) -> tuple[BoschBuderusNumberEntityDescription, ...]:
    descriptions: list[BoschBuderusNumberEntityDescription] = []
    for path, resource in _candidates(resources, OFFSET):
        assessment = assess_control(resource, context)
        minimum, maximum = resource.metadata.minimum, resource.metadata.maximum
        if (
            assessment.policy is not OFFSET_POLICY
            or not assessment.eligible
            or minimum is None
            or maximum is None
        ):
            continue
        descriptions.append(
            BoschBuderusNumberEntityDescription(
                key=_semantic_key(path, None),
                name=rrc_contracts.name(path, "de"),
                resource_path=path,
                write_policy=OFFSET_POLICY,
                native_min_value=minimum,
                native_max_value=maximum,
                native_step=assessment.ui_step,
                native_unit_of_measurement=UnitOfTemperature.CELSIUS,
                # An offset is a temperature difference, never an absolute one.
                device_class=temperature_device_class(
                    UnitOfTemperature.CELSIUS, delta=True
                ),
                mode=NumberMode.BOX,
                icon=rrc_contracts.icon(path),
                entity_category=EntityCategory.CONFIG,
                translation_key=rrc_contracts.entity_key(path, Platform.NUMBER.value),
                entity_registry_enabled_default=OFFSET_POLICY.enabled_by_default,
            )
        )
    return tuple(descriptions)


def _create_offset(
    coordinator: BoschBuderusDataUpdateCoordinator,
    description: BoschBuderusNumberEntityDescription,
) -> DeviceOffsetNumber:
    return DeviceOffsetNumber(coordinator, description)


def track_offsets(
    entry: DiscoveryLifecycle,
    coordinator: BoschBuderusDataUpdateCoordinator,
    add: AddConfigEntryEntitiesCallback,
) -> None:
    track_rrc_entities(entry, coordinator, add, build_offsets, _create_offset)


# ---------------------------------------------------------- sensitivity


@dataclass(frozen=True, kw_only=True)
class SettingDescription(SelectEntityDescription):
    """One setting of one listed radio device."""

    resource_path: str


class WindowSensitivitySelect(
    KeptObjectId, CoordinatorEntity[BoschBuderusDataUpdateCoordinator], SelectEntity
):
    """CT-E05: the sensitivity of the open window detection of a valve.

    Levels with exact values (high 0.5, medium 1.5, low 2.5); only those
    within the advertised limits and on the step are offered (SYSTEM-10),
    and the write path refuses any other before sending. Only a reading of
    exactly the written value confirms the change.
    """

    _attr_has_entity_name = True
    entity_description: SettingDescription

    def __init__(
        self,
        coordinator: BoschBuderusDataUpdateCoordinator,
        description: SettingDescription,
    ) -> None:
        super().__init__(coordinator)
        self.entity_description = description
        self.resource_path = description.resource_path
        self._attr_options = list(description.options or ())
        self._attr_name, self._kept_object_id = control_names(
            coordinator,
            description.resource_path,
            _name(coordinator, description.resource_path),
            contract=True,
        )
        self._attr_unique_id = (
            f"{coordinator.gateway.gateway_id}:{description.key}:control"
        )

    @property
    def _resource(self) -> Resource | None:
        return _fresh(self.coordinator, self.resource_path)

    @property
    def available(self) -> bool:
        resource = self._resource
        if (
            not cloud_usable(self.coordinator)
            or resource is None
            or not offered(resource)
        ):
            return False
        assessment = assess_control(resource, context_of(self.coordinator))
        return (
            assessment.policy is SENSITIVITY_POLICY
            and assessment.eligible
            and len(resource_sensitivity_options(resource)) >= MIN_SENSITIVITY_OPTIONS
            and _listed(_displayed_list(self.coordinator), self.resource_path)
        )

    @property
    def options(self) -> list[str]:
        """The levels the current limits allow; without a current reading
        those of the discovery.

        X96: a read level the limits do not offer (another client wrote it)
        is listed too, so the selection shows it instead of unknown; the
        write path still sends only an offered level.
        """
        resource = self._resource
        if resource is None:
            return self._attr_options
        offered_levels = resource_sensitivity_options(resource)
        current = sensitivity_level(resource)
        return [
            name
            for name in SENSITIVITY_LEVELS
            if name in offered_levels or name == current
        ]

    @property
    def current_option(self) -> str | None:
        return sensitivity_level(self._resource)

    async def async_select_option(self, option: str) -> None:
        await async_set_control(
            self.coordinator,
            self.resource_path,
            SENSITIVITY_LEVELS[option],
            SENSITIVITY_POLICY,
        )

    @property
    def device_info(self) -> DeviceInfo:
        return device_info_for_resource(self.coordinator, self.resource_path)


def build_sensitivities(
    resources: Mapping[str, Resource], context: ControlContext
) -> tuple[SettingDescription, ...]:
    descriptions: list[SettingDescription] = []
    for path, resource in _candidates(resources, SENSITIVITY):
        assessment = assess_control(resource, context)
        if assessment.policy is not SENSITIVITY_POLICY or not assessment.eligible:
            continue
        options = resource_sensitivity_options(resource)
        if len(options) < MIN_SENSITIVITY_OPTIONS:
            # SYSTEM-10: no selection that offers one level or none.
            continue
        descriptions.append(
            SettingDescription(
                key=_semantic_key(path, None),
                resource_path=path,
                options=list(options),
                translation_key=rrc_contracts.entity_key(path, Platform.SELECT.value),
                icon=rrc_contracts.icon(path),
                entity_category=EntityCategory.CONFIG,
                entity_registry_enabled_default=SENSITIVITY_POLICY.enabled_by_default,
            )
        )
    return tuple(descriptions)


def _create_sensitivity(
    coordinator: BoschBuderusDataUpdateCoordinator, description: SettingDescription
) -> WindowSensitivitySelect:
    return WindowSensitivitySelect(coordinator, description)


def track_sensitivities(
    entry: DiscoveryLifecycle,
    coordinator: BoschBuderusDataUpdateCoordinator,
    add: AddConfigEntryEntitiesCallback,
) -> None:
    track_rrc_entities(
        entry, coordinator, add, build_sensitivities, _create_sensitivity
    )


# -------------------------------------------------------- valve problem


@dataclass(frozen=True, kw_only=True)
class ValveDescription(BinarySensorEntityDescription):
    """The valve status of one listed radiator thermostat."""

    resource_path: str
    device_id: int


class ValveProblemBinarySensor(
    CoordinatorEntity[BoschBuderusDataUpdateCoordinator], BinarySensorEntity
):
    """CT-E09: on while the valve reports a problem (adaption waiting, too
    tight, adjustment range too big or too small, error position); enabled
    by default.

    ``etrv/status`` arrives as a string array (TC100.2) or as a list of
    objects with a ``valve`` state; both are read.
    """

    _attr_has_entity_name = True
    _attr_device_class = BinarySensorDeviceClass.PROBLEM
    entity_description: ValveDescription

    def __init__(
        self,
        coordinator: BoschBuderusDataUpdateCoordinator,
        description: ValveDescription,
    ) -> None:
        super().__init__(coordinator)
        self.entity_description = description
        self.resource_path = description.resource_path
        self._attr_name = grouped_entity_name(
            coordinator,
            description.resource_path,
            _name(coordinator, description.resource_path),
        )
        # E07: on the device, outside the status path (a list, whose former
        # field entries the registry cleanup removes).
        self._attr_unique_id = (
            f"{coordinator.gateway.gateway_id}:devices:"
            f"device{description.device_id}:valve_problem"
        )

    @property
    def _resource(self) -> Resource | None:
        snapshot = self.coordinator.display_snapshot(self.resource_path)
        if snapshot is None or not snapshot.available:
            return None
        return snapshot.resource

    @property
    def available(self) -> bool:
        resource = self._resource
        return (
            cloud_usable(self.coordinator)
            and resource is not None
            and offered(resource)
            and _listed(_displayed_list(self.coordinator), self.resource_path)
        )

    @property
    def is_on(self) -> bool | None:
        status = valve_status(self._resource)
        return status.problem if status is not None else None

    @property
    def extra_state_attributes(self) -> Mapping[str, Any]:
        """The known problem states, lower case; never an unknown word."""
        status = valve_status(self._resource)
        problems = status.problems if status is not None else ()
        return {"valve_problems": [problem.lower() for problem in problems]}

    @property
    def device_info(self) -> DeviceInfo:
        return device_info_for_resource(self.coordinator, self.resource_path)


def build_valve_problems(
    resources: Mapping[str, Resource], _context: ControlContext
) -> tuple[ValveDescription, ...]:
    descriptions: list[ValveDescription] = []
    for path, _resource in _candidates(resources, STATUS):
        parts = split(path)
        if parts is None or parts.subfolder != VALVE:
            continue
        descriptions.append(
            ValveDescription(
                key=f"devices:device{parts.device_id}:valve_problem",
                resource_path=path,
                device_id=parts.device_id,
                translation_key=rrc_contracts.entity_key(
                    path, Platform.BINARY_SENSOR.value
                ),
            )
        )
    return tuple(descriptions)


def _create_valve_problem(
    coordinator: BoschBuderusDataUpdateCoordinator, description: ValveDescription
) -> ValveProblemBinarySensor:
    return ValveProblemBinarySensor(coordinator, description)


def track_valve_problems(
    entry: DiscoveryLifecycle,
    coordinator: BoschBuderusDataUpdateCoordinator,
    add: AddConfigEntryEntitiesCallback,
) -> None:
    track_rrc_entities(
        entry, coordinator, add, build_valve_problems, _create_valve_problem
    )


# ---------------------------------------------------- valve calibration

# P12.1: the outcomes of a press, shown as the attribute calibration_result.
RESULT_RUNNING: Final = "running"
RESULT_CONFIRMED: Final = "confirmed"
RESULT_PROBLEM: Final = "problem"
RESULT_NOT_CONFIRMED: Final = "sent_not_confirmed"
# The wait between the status reads; tests replace it.
_sleep = asyncio.sleep


@dataclass(frozen=True, kw_only=True)
class CalibrationDescription(ButtonEntityDescription):
    """The calibration trigger of one listed radiator thermostat."""

    resource_path: str
    status_path: str


class ValveCalibrationButton(
    KeptObjectId, CoordinatorEntity[BoschBuderusDataUpdateCoordinator], ButtonEntity
):
    """P12.1: start the calibration of a valve; disabled by default.

    A press reads the trigger and the valve status again, then sends "true"
    exactly once. The trigger has no state that shows the change, so the
    valve status is read every 10 seconds, at most six times, in the
    background: the attribute ``calibration_result`` becomes ``confirmed``
    (the valve adapts, moves to its start position or newly reports a
    successful adaption), ``problem`` (a new valve problem) or
    ``sent_not_confirmed`` (nothing of that within one minute, or no status
    to read). A second press while the status is still read is refused
    unsent. Expected, untested on hardware.
    """

    _attr_has_entity_name = True
    entity_description: CalibrationDescription

    def __init__(
        self,
        coordinator: BoschBuderusDataUpdateCoordinator,
        description: CalibrationDescription,
    ) -> None:
        super().__init__(coordinator)
        self.entity_description = description
        self.resource_path = description.resource_path
        # The reading is the contract's "Valve calibration"; the button
        # names the action.
        self._attr_name, self._kept_object_id = control_names(
            coordinator,
            description.resource_path,
            localize(
                coordinator.hass.config.language,
                "Ventil kalibrieren",
                "Calibrate valve",
            ),
            contract=True,
        )
        self._attr_unique_id = (
            f"{coordinator.gateway.gateway_id}:{description.key}:control"
        )
        self._result: str | None = None
        self._finished_at: str | None = None
        self._task: asyncio.Task[None] | None = None
        # Set from the start of a press until its request is sent or
        # refused: a second press meanwhile sends nothing.
        self._pressing = False

    @property
    def available(self) -> bool:
        resource = _fresh(self.coordinator, self.resource_path)
        return (
            cloud_usable(self.coordinator)
            and calibration_writable(resource)
            and _listed(_displayed_list(self.coordinator), self.resource_path)
        )

    @property
    def extra_state_attributes(self) -> Mapping[str, Any]:
        return {
            "calibration_result": self._result,
            "calibration_finished_at": self._finished_at,
        }

    @property
    def running(self) -> bool:
        return self._pressing or (self._task is not None and not self._task.done())

    async def async_press(self) -> None:
        if self.running:
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="rrc_valve_calibration_running",
            )
        self._pressing = True
        try:
            await self._async_press()
        finally:
            self._pressing = False

    async def _async_press(self) -> None:
        coordinator = self.coordinator
        gateway_id = coordinator.gateway.gateway_id
        path = self.resource_path
        status_path = self.entity_description.status_path
        before: list[frozenset[str] | None] = []
        sent: list[bool] = []

        async def operation() -> tuple[Resource, ...]:
            current = await coordinator.client.get_resource(gateway_id, path)
            if not calibration_writable(current) or current.path != path:
                raise WriteValidationError("The valve calibration is not offered")
            status = await self._read_status(status_path)
            before.append(valve_states(status))
            ensure_send_window(0.0)
            try:
                await coordinator.client.put_resource_value(
                    gateway_id, path, CALIBRATION_VALUE
                )
            except (RequestTimeout, ServiceUnavailable) as err:
                if never_sent(err):
                    raise
                # The outcome is open: the valve status decides, never a
                # second request.
            except PointTError as err:
                if (refused := refusal_from(err)) is not None:
                    coordinator.note_rrc_write_sent(path)
                    raise refused from err
                raise
            coordinator.note_rrc_write_sent(path)
            sent.append(True)
            return (status,) if status is not None else ()

        await async_run_rrc_write(coordinator, path, operation)
        if not sent:
            return
        start = before[0] if before else None
        if start is None:
            # No valve status to read: nothing can confirm it.
            self._finish(RESULT_NOT_CONFIRMED)
            return
        self._result, self._finished_at = RESULT_RUNNING, None
        self.async_write_ha_state()
        self._task = self.hass.async_create_background_task(
            self._async_confirm(start, status_path),
            f"{DOMAIN} valve calibration {self.entity_id}",
        )

    async def _read_status(self, status_path: str) -> Resource | None:
        """One read of the valve status; ``None`` when it fails or the
        device has none."""
        if status_path not in self.coordinator.resources:
            return None
        try:
            return await self.coordinator.client.get_resource(
                self.coordinator.gateway.gateway_id, status_path
            )
        except RateLimited:
            raise
        except PointTError:
            return None

    async def _async_confirm(self, before: frozenset[str], status_path: str) -> None:
        """Read the valve status every 10 s, at most six times."""
        seen_start = False
        result: str | None = None
        for _ in range(CALIBRATION_READS):
            await _sleep(CALIBRATION_INTERVAL)
            readings: list[Resource | None] = []

            async def read(
                readings: list[Resource | None] = readings,
            ) -> tuple[Resource, ...]:
                status = await self._read_status(status_path)
                readings.append(status)
                return (status,) if status is not None else ()

            try:
                # Serialised with polling; the reading is published.
                await self.coordinator.async_run_rrc_operation(
                    status_path, read, require_snapshot=False
                )
            except RateLimited:
                break
            except PointTError:
                continue
            step = calibration_step(before, valve_states(readings[0]))
            if step == "problem":
                result = RESULT_PROBLEM
                break
            if step == "finished":
                result = RESULT_CONFIRMED
                break
            seen_start = seen_start or step == "started"
        if result is None:
            result = RESULT_CONFIRMED if seen_start else RESULT_NOT_CONFIRMED
        self._finish(result)

    def _finish(self, result: str) -> None:
        self._result = result
        self._finished_at = dt_util.utcnow().isoformat()
        if self.hass is not None and self.entity_id:
            self.async_write_ha_state()

    async def async_will_remove_from_hass(self) -> None:
        if self._task is not None and not self._task.done():
            self._task.cancel()
        await super().async_will_remove_from_hass()

    @property
    def device_info(self) -> DeviceInfo:
        return device_info_for_resource(self.coordinator, self.resource_path)


def build_calibrations(
    resources: Mapping[str, Resource], _context: ControlContext
) -> tuple[CalibrationDescription, ...]:
    """A button only for a listed valve whose trigger is writable."""
    descriptions: list[CalibrationDescription] = []
    for path, resource in _candidates(resources, VALVE_CALIBRATION):
        parts = split(path)
        if (
            parts is None
            or parts.subfolder != VALVE
            or not calibration_writable(resource)
        ):
            continue
        descriptions.append(
            CalibrationDescription(
                key=_semantic_key(path, None),
                resource_path=path,
                status_path=f"/devices/device{parts.device_id}/{VALVE}/{STATUS}",
                translation_key=rrc_contracts.entity_key(path, Platform.BUTTON.value),
                icon=rrc_contracts.icon(path),
                entity_category=EntityCategory.CONFIG,
                entity_registry_enabled_default=False,
            )
        )
    return tuple(descriptions)


def _create_calibration(
    coordinator: BoschBuderusDataUpdateCoordinator,
    description: CalibrationDescription,
) -> ValveCalibrationButton:
    return ValveCalibrationButton(coordinator, description)


def track_calibrations(
    entry: DiscoveryLifecycle,
    coordinator: BoschBuderusDataUpdateCoordinator,
    add: AddConfigEntryEntitiesCallback,
) -> None:
    track_rrc_entities(entry, coordinator, add, build_calibrations, _create_calibration)


TRACKERS: Mapping[Platform, Tracker] = MappingProxyType(
    {
        Platform.BINARY_SENSOR: track_valve_problems,
        Platform.BUTTON: track_calibrations,
        Platform.NUMBER: track_offsets,
        Platform.SELECT: track_sensitivities,
    }
)
