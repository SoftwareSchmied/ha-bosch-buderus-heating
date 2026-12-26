"""Combined hot-water readings and operation controls for PointT circuits."""

from __future__ import annotations

import math
import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

from homeassistant.components.button import ButtonEntity, ButtonEntityDescription
from homeassistant.components.water_heater import WaterHeaterEntity
from homeassistant.const import ATTR_TEMPERATURE, EntityCategory, UnitOfTemperature
from homeassistant.core import callback
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.restore_state import (
    ExtraStoredData,
    RestoredExtraData,
    RestoreEntity,
)
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from homeassistant.util.unit_conversion import TemperatureDeltaConverter

from . import rrc
from .const import DOMAIN
from .control import HeldCapabilities, async_set_control, track_control_entities
from .coordinator import BoschBuderusDataUpdateCoordinator, Freshness, SnapshotSource
from .device import device_info_for_resource, grouped_entity_name
from .device_family import FAMILY_WDDW2
from .dhw_instant import is_instant_zero
from .dhw_levels import LEVELS, PROGRAM_MODES, active_level
from .entity_resources import fresh_resource, temperature
from .ha_compat import temperature_members, temperature_unit
from .held_readings import cloud_usable, held_snapshot
from .hot_water_type import (
    COMBINATION_BOILER,
    FRESH_WATER_STATION,
    component_rows,
    hot_water_type,
)
from .i18n import localize
from .legacy_bus_controls import (
    CAN_DHW_MODE_POLICY,
    EMS1_DHW_MODE_POLICY,
    LEGACY_BUSES,
)
from .numbers import snap_to_grid
from .platform_scope import DiscoveryLifecycle
from .pointt import Resource
from .rrc_contract_dhw import OPERATION_MODE_POLICY as RRC_OPERATION_MODE_POLICY
from .rrc_service_values import appliance_hot_water_state
from .unit_contracts import TEMPERATURE_UNITS
from .wddw2_controls import WDDW2_MANUAL_SETPOINT_POLICY, WDDW2_OPERATION_MODE_POLICY
from .wddw2_presets import async_set_mode, last_manual, remember, restore
from .write_confirmation import awaiting_attributes
from .writes import (
    DHW_CURRENT_SETPOINT_POLICY,
    DHW_LEVEL_POLICY,
    DHW_OPERATION_MODE_POLICY,
    DHW_SETPOINT_RESET_VALUE,
    ControlContext,
    EnumWritePolicy,
    NumberWritePolicy,
    assess_control,
    context_of,
)

if TYPE_CHECKING:
    from homeassistant.components.water_heater.const import WaterHeaterEntityFeature
else:
    from homeassistant.components.water_heater import WaterHeaterEntityFeature

_MODE_PATH = re.compile(r"^(/dhwCircuits/dhw\d+)/operationMode$")
# Keep the exact wire spelling. In particular, `eco` denotes Eco+, not Eco.
# P09.8: a mode read as "off" is Off on every gateway; "Off" comes first, so
# it is the code written when both are advertised.
_OPERATIONS = {
    "Off": "off",
    "off": "off",
    "low": "low",
    "high": "high",
    "ownprogram": "ownprogram",
    "eco": "eco",
    "HCprogram": "follow_heating_program",
}
# P17.3: the modes of a WDDW2 electric water heater, each with a state of
# its own ("eco" there is not the Eco+ of the other gateways).
_WDDW2_OPERATIONS = {
    "eco": "wddw2_eco",
    "manual": "wddw2_manual",
    "smart": "wddw2_smart",
    "scheduling": "wddw2_scheduling",
    # P92: the uses of a Tronic control panel, offered where the device lists
    # them (``wddw2_presets``); a device that only reports one shows it.
    "handWash": "wddw2_hand_wash",
    "shower": "wddw2_shower",
    "bath": "wddw2_bath",
    "dishWash": "wddw2_dish_wash",
}
# P17.2: hot water of an iCom system on an EMS1 or CAN bus: off, on (always)
# and automatic, each bus with its own codes.
_LEGACY_BUS_OPERATIONS = {
    "off": "off",
    "Always_Off": "off",
    "on": "legacy_bus_on",
    "Always_On": "legacy_bus_on",
    "auto": "legacy_bus_auto",
    "Automatic": "legacy_bus_auto",
}
_POLICIES = (
    DHW_OPERATION_MODE_POLICY,
    RRC_OPERATION_MODE_POLICY,
    WDDW2_OPERATION_MODE_POLICY,
    EMS1_DHW_MODE_POLICY,
    CAN_DHW_MODE_POLICY,
)
_SETPOINT_PATH = re.compile(r"^(/dhwCircuits/dhw\d+)/currentSetpoint$")
# The step of the temperature control where the device reports none (whole
# degrees).
TARGET_STEP = 1.0
# X94: the operation ``water_heater.turn_on`` takes without a known last one
# (the own schedule first), else the first offered one.
_TURN_ON_ORDER = ("ownprogram", "legacy_bus_auto", "wddw2_scheduling")
_LAST_ON = "last_on_operation"
# P92: the last manual temperature of a WDDW2 with uses, kept over a restart.
_LAST_MANUAL = "last_manual_setpoint"


@dataclass(frozen=True, slots=True)
class TargetControl:
    """P09.1: what the temperature control of the water heater writes.

    ``resource``: the current setpoint where the gateway reports it as
    writable, else the level that is active now; ``guards``: the readings
    that chose it (the mode, the level of the schedule), read again with
    the write."""

    resource: Resource
    policy: NumberWritePolicy
    minimum: float
    maximum: float
    guards: tuple[Resource, ...]


def track_pointt_water_heaters(
    entry: DiscoveryLifecycle,
    coordinator: BoschBuderusDataUpdateCoordinator,
    add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add each discovered circuit once, including later metadata recovery."""
    seen: set[str] = set()
    # X105: the circuit of each path, worked out once, and one water heater
    # per circuit that is not shown yet, asked again on every pass.
    roots: dict[str, str | None] = {}
    waiting: dict[str, PointTWaterHeater] = {}

    @callback
    def discover() -> None:
        # P92: the manual temperature of a WDDW2 with uses, for "manual".
        remember(coordinator)
        additions = []
        for path in coordinator.data or {}:
            if path not in roots:
                match = _MODE_PATH.fullmatch(path)
                roots[path] = match[1] if match is not None else None
            root = roots[path]
            if root is None or root in seen:
                continue
            if (probe := waiting.get(root)) is None:
                entity = waiting[root] = PointTWaterHeater(coordinator, root)
            elif probe.available or path in coordinator.stored_resources():
                # Shown now: added as built now, as on its first pass.
                entity = PointTWaterHeater(coordinator, root)
            else:
                continue
            if not entity.available:
                if path not in coordinator.stored_resources():
                    continue
                # Started with the stored inventory (P47): add it unavailable,
                # but only if a normal start with these values would add it.
                with coordinator.stored_as_fresh():
                    if not entity.available:
                        continue
            seen.add(root)
            waiting.pop(root, None)
            additions.append(entity)
        if additions:
            add_entities(additions)

    entry.async_on_unload(coordinator.async_add_listener(discover))
    discover()


@temperature_members
class PointTWaterHeater(
    HeldCapabilities,
    CoordinatorEntity[BoschBuderusDataUpdateCoordinator],
    WaterHeaterEntity,
    RestoreEntity,
):
    """The circuit's own readings, its mode and, where the gateway allows,
    a temperature control (P09.1).

    The control changes the current setpoint where the gateway reports it as
    writable, else the level that is active now: comfort, eco or eco+, the
    level of the current schedule point, or comfort on a combination boiler.
    It offers none while hot water is off. The temperature shown is the one
    the control writes (X71): the level while the control writes it, else the
    reported setpoint."""

    _attr_has_entity_name = True
    _attr_translation_key = "pointt_dhw"
    _attr_native_temperature_unit = UnitOfTemperature.CELSIUS
    _attr_precision = 0.1
    # X94: the last operation other than off, for turn_on.
    _last_on: str | None = None

    def __init__(
        self, coordinator: BoschBuderusDataUpdateCoordinator, root: str
    ) -> None:
        super().__init__(coordinator)
        self.root = root
        self._target_not_before: datetime | None = self._mode_write_time()
        key = root.strip("/").replace("/", ":")
        self._attr_unique_id = f"{coordinator.gateway.gateway_id}:{key}:water_heater"
        self._attr_name = grouped_entity_name(
            coordinator, root + "/operationMode", ""
        ).rstrip(" \N{EN DASH}")

    def _mode_write_time(self) -> datetime | None:
        mode = (self.coordinator.data or {}).get(self.root + "/operationMode")
        if mode is not None and mode.source is SnapshotSource.WRITE:
            return mode.last_attempt or mode.last_success
        return None

    @callback
    def _handle_coordinator_update(self) -> None:
        # Mode and temperature polling use separate groups. Keep the write's
        # freshness boundary even when the mode alone has been polled again;
        # a later level write (P09.1) keeps its own.
        if (written_at := self._mode_write_time()) is not None:
            self._target_not_before = _latest(self._target_not_before, written_at)
        self._remember_on()
        super()._handle_coordinator_update()

    def _remember_on(self) -> None:
        """X94: keep the operation other than off."""
        operation = self.current_operation
        if operation is not None and operation != "off":
            self._last_on = operation

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        if (extra := await self.async_get_last_extra_data()) is not None:
            restored = extra.as_dict().get(_LAST_ON)
            if self._last_on is None and isinstance(restored, str) and restored:
                self._last_on = restored
            restore(self.coordinator, self.root, extra.as_dict().get(_LAST_MANUAL))
        self._remember_on()

    @property
    def extra_restore_state_data(self) -> ExtraStoredData | None:
        stored: dict[str, Any] = {}
        if self._last_on is not None:
            stored[_LAST_ON] = self._last_on
        if (manual := last_manual(self.coordinator, self.root)) is not None:
            stored[_LAST_MANUAL] = manual
        return RestoredExtraData(stored) if stored else None

    def _resource(self, suffix: str) -> Resource | None:
        # H-B3-2: over a short cloud blip the last good reading stays shown.
        # I194: also while a change awaits confirmation (marked by the
        # attribute awaiting_confirmation).
        resource = fresh_resource(
            self.coordinator, self.root + "/" + suffix, held=True, awaiting=True
        )
        return resource if resource is not None and not resource.references else None

    @property
    def _wddw2(self) -> bool:
        """P17.3: a WDDW2 electric water heater (its reported device type)."""
        return context_of(self.coordinator).family == FAMILY_WDDW2

    @property
    def _operations(self) -> dict[str, str]:
        """Wire codes and their operations, the same on every gateway except
        a WDDW2, which has modes of its own."""
        if self._wddw2:
            return _WDDW2_OPERATIONS
        context = context_of(self.coordinator)
        if context.icom and context.bus in LEGACY_BUSES:
            return _LEGACY_BUS_OPERATIONS
        return _OPERATIONS

    def _mode_reading(self) -> Resource | None:
        """The mode reading; on a room controller also one it does not use
        now (``used`` false), which stays shown and refuses every change. Not
        available or malformed flags leave no reading, so no water heater."""
        resource = self._resource("operationMode")
        if resource is not None or not context_of(self.coordinator).rrc_plant:
            return resource
        snapshot = held_snapshot(
            self.coordinator, self.root + "/operationMode", awaiting=True
        )
        if (
            not cloud_usable(self.coordinator)
            or snapshot is None
            or not snapshot.available
            or snapshot.freshness is not Freshness.FRESH
            or snapshot.resource.references
            or not snapshot.resource.has_value
            or rrc.flag_state(snapshot.resource) != "unused"
        ):
            return None
        return snapshot.resource

    @property
    def _shown_mode(self) -> Resource | None:
        """The mode reading as shown: any text, also a code not known here
        (it shows no operation and offers no change)."""
        resource = self._mode_reading()
        if (
            resource is None
            or resource.metadata.resource_type != "stringValue"
            or resource.metadata.unit not in (None, "")
            or not isinstance(resource.value, str)
            or not resource.value.strip()
        ):
            return None
        return resource

    @property
    def _mode(self) -> Resource | None:
        """The mode reading with a known code: what a change starts from."""
        resource = self._shown_mode
        if resource is None or resource.value not in self._operations:
            return None
        return resource

    @property
    def available(self) -> bool:
        # The temperatures stay shown while the mode is one not known here.
        return self._shown_mode is not None

    @property
    def current_operation(self) -> str | None:
        mode = self._mode
        if mode is not None:
            return self._operations[str(mode.value)]
        # Shown only: a known code in another case (``off`` for ``Off``);
        # an unknown code shows no operation.
        shown = self._shown_mode
        if shown is None:
            return None
        folded = {raw.casefold(): value for raw, value in self._operations.items()}
        return folded.get(str(shown.value).strip().casefold())

    @property
    def _hot_water_type(self) -> str:
        """Cylinder, fresh water station or combination boiler."""
        resources = self.coordinator.resources or {}
        dhw_type = resources.get(self.root + "/dhwType")
        return hot_water_type(
            self.root,
            component_rows(resources.get("/system/info")),
            dhw_type.value if dhw_type is not None else None,
        )

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """The kind of hot water, always; on a room controller also the hot
        water state the appliance reports with the mode (L-50: off, eco,
        intelli, comfort or unknown), none without such a report. Shown
        only: it locks no mode."""
        attributes: dict[str, Any] = {"hot_water_type": self._hot_water_type}
        if context_of(self.coordinator).rrc_plant:
            state = appliance_hot_water_state(self._shown_mode)
            if state is not None:
                attributes["appliance_hot_water_state"] = state
        # I194: a sent change of one of its settings awaits confirmation.
        attributes.update(
            awaiting_attributes(self.coordinator, self.root, below=True) or {}
        )
        return attributes

    @property
    def native_current_temperature(self) -> float | None:
        if self._hot_water_type == FRESH_WATER_STATION:
            # The outlet temperature of the station, with the same checks;
            # without one the usual reading.
            outlet = fresh_resource(
                self.coordinator, self.root + "/outTemp", displayed=True, held=True
            )
            shown = temperature(
                outlet if outlet and not outlet.references else None,
                icom=context_of(self.coordinator).icom,
            )
            if shown is not None:
                return shown
        # The same reading as the hot-water temperature sensor: local first
        # (P13), with the usual checks. Mode, targets and writes stay cloud.
        resource = fresh_resource(
            self.coordinator, self.root + "/actualTemp", displayed=True, held=True
        )
        if resource is not None and is_instant_zero(
            self.coordinator, resource.path, resource.value
        ):
            return None
        return temperature(
            resource if resource and not resource.references else None,
            icom=context_of(self.coordinator).icom,
        )

    @property
    def native_target_temperature(self) -> float | None:
        control = self._target_control()
        if control is not None and control.policy is not DHW_CURRENT_SETPOINT_POLICY:
            # X71: the number shown is the one the control writes: the level
            # that is active now (a WDDW2: its manual setpoint, P17.3), also
            # while the reported setpoint differs (extra hot water, thermal
            # disinfection), so a step from it changes that level as shown.
            return temperature(control.resource, icom=context_of(self.coordinator).icom)
        if (
            self._hot_water_type == COMBINATION_BOILER
            and self.current_operation != "off"
        ):
            # A combination boiler heats to its comfort level; without one
            # the reported setpoint. With hot water off it heats to none
            # (X94): the reported setpoint, as on every other circuit.
            comfort = temperature(self._resource("temperatureLevels/high"))
            if comfort is not None:
                return comfort
        # The reported active setpoint, without a control or where the control
        # writes it itself.
        snapshots = self.coordinator.data or {}
        target = snapshots.get(self.root + "/currentSetpoint")
        written_at = _latest(self._mode_write_time(), self._target_not_before)
        if (
            written_at is not None
            and target is not None
            and (target.last_success is None or target.last_success < written_at)
        ):
            # Confirmation of a mode or level write does not confirm its new
            # setpoint. Wait for the next regular reading instead of showing
            # the old one.
            return None
        return temperature(
            self._resource("currentSetpoint"), icom=context_of(self.coordinator).icom
        )

    def _active_level(self, read: Any) -> tuple[str, tuple[Resource, ...]] | None:
        """The level that is active now and the readings that say so: the
        level of the mode (comfort, eco, eco+), of the current schedule point
        in a program, or comfort on a combination boiler. None while hot
        water is off or the level is off or not known."""
        mode = self._mode
        if mode is None or not isinstance(mode.value, str):
            return None
        code = mode.value
        off = self._operations.get(code) == "off"
        combi = self._hot_water_type == COMBINATION_BOILER
        current = (
            read("currentTemperatureLevel")
            if not off and not combi and code in PROGRAM_MODES
            else None
        )
        if current is not None and current.metadata.resource_type != "stringValue":
            current = None
        level = active_level(
            code,
            off=off,
            combi=combi,
            current_level=current.value if current is not None else None,
        )
        if level is None:
            return None
        return level, (mode,) if current is None else (mode, current)

    def _target_control(self, *, strict: bool = False) -> TargetControl | None:
        """P09.1: the setting the temperature control writes, if any.

        Never on a room controller (its hot water temperature is a number of
        its own). ``strict`` for a change: readings of a successful cloud
        cycle, as every write needs; the display keeps the held ones."""
        context = context_of(self.coordinator)
        if context.rrc_plant:
            return None

        def read(suffix: str) -> Resource | None:
            if not strict:
                return self._resource(suffix)
            resource = fresh_resource(self.coordinator, f"{self.root}/{suffix}")
            return (
                resource if resource is not None and not resource.references else None
            )

        if self._wddw2:
            # P17.3: a WDDW2 sets the temperature of its manual mode.
            return self._wddw2_target(read, context)
        level = self._active_level(read)
        if level is None:
            return None
        setpoint = read("currentSetpoint")
        if (
            control := _settable(
                setpoint, DHW_CURRENT_SETPOINT_POLICY, context, level[1]
            )
        ) is not None:
            return control
        return _settable(
            read(f"temperatureLevels/{level[0]}"), DHW_LEVEL_POLICY, context, level[1]
        )

    def _wddw2_target(
        self, read: Callable[[str], Resource | None], context: ControlContext
    ) -> TargetControl | None:
        """P17.3: the manual setpoint of a WDDW2, in its manual mode only
        (both spellings of the path). Expected, untested on a real device."""
        mode = self._mode
        if mode is None or mode.value != "manual":
            return None
        setpoint = read("manualsetpoint") or read("manualSetpoint")
        return _settable(setpoint, WDDW2_MANUAL_SETPOINT_POLICY, context, (mode,))

    def _writable(self) -> tuple[EnumWritePolicy, dict[str, str]] | None:
        """The mode's write policy and each offered operation's wire code.

        The first advertised code of an operation wins, in the order of
        ``_OPERATIONS`` ("Off" before "off").
        """
        mode = self._mode
        if mode is None:
            return None
        assessment = assess_control(mode, context_of(self.coordinator))
        policy = assessment.policy
        if (
            not assessment.eligible
            or not isinstance(policy, EnumWritePolicy)
            or policy not in _POLICIES
            or assessment.current_value_issue is not None
        ):
            return None
        codes: dict[str, str] = {}
        for raw, value in self._operations.items():
            if raw in assessment.options:
                codes.setdefault(value, raw)
        return policy, codes

    @property
    def operation_list(self) -> list[str]:
        writable = self._writable()
        if writable is None:
            return []
        _policy, codes = writable
        # In the order of the operations, not of the codes.
        order = list(dict.fromkeys(self._operations.values()))
        return sorted(codes, key=order.index)

    @property
    def supported_features(self) -> WaterHeaterEntityFeature:
        features = WaterHeaterEntityFeature(0)
        operations = self.operation_list
        if operations:
            features |= WaterHeaterEntityFeature.OPERATION_MODE
        if "off" in operations and any(item != "off" for item in operations):
            # X94: off, and on again in the operation it had.
            features |= WaterHeaterEntityFeature.ON_OFF
        if self._target_control() is not None:
            features |= WaterHeaterEntityFeature.TARGET_TEMPERATURE
        return features

    async def async_turn_off(self, **kwargs: Any) -> None:
        """X94: the operation off, written like any other operation."""
        await self.async_set_operation_mode("off")

    async def async_turn_on(self, **kwargs: Any) -> None:
        """X94: hot water that is off on again: in the operation it had
        before (kept over a restart), else in the own schedule, else in the
        first offered operation. Hot water that is not off stays as it is."""
        if self.current_operation != "off":
            return
        operations = [item for item in self.operation_list if item != "off"]
        wanted = self._last_on if self._last_on in operations else None
        if wanted is None:
            wanted = next(
                (item for item in _TURN_ON_ORDER if item in operations),
                operations[0] if operations else None,
            )
        if wanted is None:
            raise ServiceValidationError(
                translation_domain=DOMAIN, translation_key="write_validation_failed"
            )
        await self.async_set_operation_mode(wanted)

    @property
    def min_temp(self) -> float:
        """The lower limit of the temperature control, in °C."""
        control = self._target_control()
        return control.minimum if control is not None else super().min_temp

    @property
    def max_temp(self) -> float:
        """The upper limit of the temperature control, in °C."""
        control = self._target_control()
        return control.maximum if control is not None else super().max_temp

    @property
    def target_temperature_step(self) -> float | None:
        """The step a change is sent in: the one the device reports for its
        setting (a WDDW2), else whole degrees."""
        control = self._target_control()
        if control is None:
            return None
        assessment = assess_control(control.resource, context_of(self.coordinator))
        return assessment.ui_step or TARGET_STEP

    def _live_capabilities(self) -> Mapping[str, Any] | None:
        # HA's base defaults would invent temperature-control bounds: only a
        # temperature control (P09.1) has limits and a step.
        if self._target_control() is not None:
            capabilities = dict(super()._live_capabilities() or {})
            if (step := capabilities.get("target_temp_step")) is not None:
                # HA converts the limits, but passes the step through: one
                # degree Celsius is 1.8 °F.
                capabilities["target_temp_step"] = round(
                    TemperatureDeltaConverter.convert(
                        step,
                        temperature_unit(self),
                        self.hass.config.units.temperature_unit,
                    ),
                    4,
                )
            return capabilities
        # From Home Assistant 2026.12 the temperature unit is a capability too;
        # it stays, as before it was a state attribute of every water heater.
        capabilities = {
            key: value
            for key, value in (super()._live_capabilities() or {}).items()
            if key == "temperature_unit"
        }
        if self.operation_list:
            capabilities["operation_list"] = self.operation_list
        return capabilities

    @property
    def device_info(self) -> DeviceInfo:
        return device_info_for_resource(self.coordinator, self.root)

    async def async_set_operation_mode(self, operation_mode: str) -> None:
        mode = self._mode
        writable = self._writable()
        if mode is None or writable is None or operation_mode not in writable[1]:
            raise ServiceValidationError(
                translation_domain=DOMAIN, translation_key="write_validation_failed"
            )
        policy, codes = writable
        # P92: "manual" of a WDDW2 with uses goes as its manual temperature.
        await async_set_mode(
            self.coordinator, mode, codes[operation_mode], policy, expected=(mode,)
        )

    async def async_set_temperature(self, **kwargs: Any) -> None:
        """P09.1: write the setting of the temperature control once and
        confirm it; nothing is sent without one (hot water off, the level
        off or not writable)."""
        value = kwargs.get(ATTR_TEMPERATURE)
        operation = kwargs.get("operation_mode")
        if (
            isinstance(value, bool)
            or not isinstance(value, int | float)
            or not math.isfinite(value)
            or (operation is not None and operation != self.current_operation)
        ):
            raise ServiceValidationError(
                translation_domain=DOMAIN, translation_key="write_validation_failed"
            )
        control = self._target_control(strict=True)
        if control is None:
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="pointt_dhw_temperature_read_only",
            )
        await async_set_control(
            self.coordinator,
            control.resource.path,
            self._native_target(float(value), control),
            control.policy,
            expected=control.guards,
            fresh=(control.resource,),
        )
        if control.policy is DHW_LEVEL_POLICY:
            # The setpoint of the new level comes with the next reading.
            self._target_not_before = datetime.now(UTC)
            if self.entity_id is not None:
                self.async_write_ha_state()

    def _native_target(self, value: float, control: TargetControl) -> float:
        """The value to write, in °C and without float noise.

        Home Assistant converts a target set in °F into °C (125 °F is
        51.67 °C), which never lies exactly on the device's grid: the nearest
        value of the grid is written instead (as the climates do, C31), whole
        degrees or the advertised step counted from the minimum. A target set
        in °C is written as set, so one between two steps is still refused.
        """
        if self.hass.config.units.temperature_unit == temperature_unit(self):
            return round(value, 6)
        policy = control.policy
        assessment = assess_control(control.resource, context_of(self.coordinator))
        step = assessment.ui_step or policy.step
        base = control.minimum if policy.live_step or policy.strict_grid else 0.0
        # X59: a maximum off the grid keeps a value within the limits.
        return snap_to_grid(
            value, base, step, minimum=control.minimum, maximum=control.maximum
        )


def _latest(*times: datetime | None) -> datetime | None:
    """The latest of the given times, None without any."""
    known = [moment for moment in times if moment is not None]
    return max(known) if known else None


def _settable(
    resource: Resource | None,
    policy: NumberWritePolicy,
    context: ControlContext,
    guards: tuple[Resource, ...],
) -> TargetControl | None:
    """The control over ``resource`` if its write policy is ``policy`` and
    it can be written now: reported writable, a floating point value in
    degrees Celsius and both limits (``assess_control``)."""
    if resource is None:
        return None
    assessment = assess_control(resource, context)
    if (
        not assessment.eligible
        or assessment.policy is not policy
        or TEMPERATURE_UNITS.get(resource.metadata.unit or "") != "°C"
        or assessment.minimum is None
        or assessment.maximum is None
    ):
        return None
    return TargetControl(
        resource, policy, assessment.minimum, assessment.maximum, guards
    )


# ------------------------------------------------------ setpoint reset


def setpoint_reset_descriptions(
    resources: Mapping[str, Resource], context: ControlContext
) -> tuple[ButtonEntityDescription, ...]:
    """P09.1: a circuit whose current setpoint the gateway reports as writable
    gets a reset button (writes -1), created disabled; never on a room
    controller. Expected, untested on a real device."""
    if context.rrc_plant:
        return ()
    descriptions = []
    for path, resource in resources.items():
        match = _SETPOINT_PATH.fullmatch(path)
        if match is None or f"{match[1]}/operationMode" not in resources:
            continue
        assessment = assess_control(resource, context)
        if assessment.eligible and assessment.policy is DHW_CURRENT_SETPOINT_POLICY:
            descriptions.append(
                ButtonEntityDescription(
                    key=match[1],
                    translation_key="dhw_setpoint_reset",
                    entity_category=EntityCategory.CONFIG,
                    entity_registry_enabled_default=False,
                )
            )
    return tuple(descriptions)


def track_setpoint_reset_buttons(
    entry: DiscoveryLifecycle,
    coordinator: BoschBuderusDataUpdateCoordinator,
    add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    track_control_entities(
        entry,
        coordinator,
        add_entities,
        setpoint_reset_descriptions,
        lambda owner, description: HotWaterSetpointResetButton(
            owner, description.key, description
        ),
    )


class HotWaterSetpointResetButton(
    CoordinatorEntity[BoschBuderusDataUpdateCoordinator], ButtonEntity
):
    """Reset the current hot water setpoint to the one of the active level
    (write -1 once). Confirmed by a valid reading other than -1 within the
    limits that differs from the value before or equals the setpoint of the
    active level (X71); otherwise the change counts as not confirmed and
    nothing is sent again (U-24). Expected, untested on a real device."""

    _attr_has_entity_name = True

    def __init__(
        self,
        coordinator: BoschBuderusDataUpdateCoordinator,
        root: str,
        description: ButtonEntityDescription,
    ) -> None:
        super().__init__(coordinator)
        self.entity_description = description
        self.root = root
        self.resource_path = f"{root}/currentSetpoint"
        key = self.resource_path.strip("/").replace("/", ":")
        self._attr_unique_id = f"{coordinator.gateway.gateway_id}:{key}:clear"
        self._attr_name = grouped_entity_name(
            coordinator,
            self.resource_path,
            localize(
                coordinator.hass.config.language,
                "Warmwasser-Sollwert zurücksetzen",
                "Reset hot water setpoint",
            ),
        )

    def _setpoint(self, *, strict: bool) -> Resource | None:
        """The current setpoint while it can be written."""
        context = context_of(self.coordinator)
        if context.rrc_plant:
            return None
        resource = fresh_resource(self.coordinator, self.resource_path, held=not strict)
        if resource is None or resource.references:
            return None
        assessment = assess_control(resource, context)
        if (
            not assessment.eligible
            or assessment.policy is not DHW_CURRENT_SETPOINT_POLICY
        ):
            return None
        return resource

    @property
    def available(self) -> bool:
        return self._setpoint(strict=False) is not None

    async def async_press(self) -> None:
        resource = self._setpoint(strict=True)
        if resource is None:
            raise ServiceValidationError(
                translation_domain=DOMAIN, translation_key="write_validation_failed"
            )
        await async_set_control(
            self.coordinator,
            self.resource_path,
            DHW_SETPOINT_RESET_VALUE,
            DHW_CURRENT_SETPOINT_POLICY,
            # X71: the readings of the active level, read in the same request:
            # its setpoint confirms a reset that changed nothing.
            fresh=(resource, *self._level_readings()),
        )

    def _level_readings(self) -> tuple[Resource, ...]:
        """The circuit's mode, current level, type and levels, as last read."""
        snapshots = self.coordinator.data or {}
        paths = (
            f"{self.root}/operationMode",
            f"{self.root}/currentTemperatureLevel",
            f"{self.root}/dhwType",
            *(f"{self.root}/temperatureLevels/{level}" for level in LEVELS),
        )
        return tuple(
            snapshot.resource
            for path in paths
            if (snapshot := snapshots.get(path)) is not None
            and snapshot.resource.path == path
        )

    @property
    def device_info(self) -> DeviceInfo:
        return device_info_for_resource(self.coordinator, self.resource_path)
