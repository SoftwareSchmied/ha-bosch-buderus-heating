"""The heating setpoints of the variable tariff of a K30/K40 (P11.6).

Three numbers, created disabled: the mid-price setpoint and the absolute
low-price and high-price setpoints (see ``variable_tariff_controls``). A
change reads the three values again first, sends its requests one after the
other (never one twice), reads the three values once more and works the
absolute setpoints out again. When they do not match the input, the values
read before are written back, each with its read-back, and the change ends
with an error; when even that is not confirmed, the error says so and nothing
more is sent. Expected, untested on a real installation.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING

from homeassistant.components.number import NumberDeviceClass, NumberMode
from homeassistant.const import EntityCategory, UnitOfTemperature
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN
from .control import cloud_down_error, refuse_in_hold, refused_error, track_entity_once
from .coordinator import Freshness
from .device import device_info_for_resource
from .held_readings import cloud_usable
from .number_temperature import TemperatureNumber
from .pointt import (
    AuthenticationError,
    PointTError,
    RateLimited,
    Resource,
    WriteNotConfirmed,
    WriteRefused,
    WriteValidationError,
)
from .variable_tariff_controls import (
    DELTA_POLICY,
    HIGH_DELTA_PATH,
    LOW_DELTA_PATH,
    MID_PATH,
    MID_POLICY,
    SETPOINT_PATHS,
    STEP,
    TRANSLATION_KEYS,
    UNIQUE_SUFFIXES,
    Setpoint,
    Setpoints,
    limits,
    setpoints,
    target,
    writes,
)
from .writes import WriteBusy, assess_control, context_of, validate_control_value

if TYPE_CHECKING:
    from homeassistant.helpers.device_registry import DeviceInfo
    from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

    from .coordinator import BoschBuderusDataUpdateCoordinator
    from .platform_scope import DiscoveryLifecycle

# The messages of a change that did not end as asked.
MISMATCH_KEY = "vtn_conversion_mismatch"
RESTORE_KEY = "vtn_restore_not_confirmed"
UNCHECKED_KEY = "vtn_result_unknown"
_PATHS: Mapping[Setpoint, str] = {
    Setpoint.MID: MID_PATH,
    Setpoint.LOW: LOW_DELTA_PATH,
    Setpoint.HIGH: HIGH_DELTA_PATH,
}


def _readings(
    coordinator: BoschBuderusDataUpdateCoordinator,
) -> dict[str, Resource | None]:
    """The current readings of the three paths (None: no current one)."""
    result: dict[str, Resource | None] = {}
    for path in SETPOINT_PATHS:
        snapshot = coordinator.display_snapshot(path)
        result[path] = (
            snapshot.resource
            if snapshot is not None
            and snapshot.available
            and snapshot.freshness is Freshness.FRESH
            and snapshot.resource.path == path
            else None
        )
    return result


def offered(
    readings: Mapping[str, Resource | None], coordinator: object | None = None
) -> bool:
    """All three paths reported as writable, each with both limits."""
    context = context_of(coordinator)
    for path in SETPOINT_PATHS:
        resource = readings.get(path)
        if resource is None:
            return False
        assessment = assess_control(resource, context)
        if (
            not assessment.eligible
            or assessment.policy not in (MID_POLICY, DELTA_POLICY)
            or resource.metadata.minimum is None
            or resource.metadata.maximum is None
        ):
            return False
    return True


def _policy(path: str) -> object:
    return MID_POLICY if path == MID_PATH else DELTA_POLICY


async def async_set_setpoint(
    coordinator: BoschBuderusDataUpdateCoordinator, setpoint: Setpoint, value: float
) -> None:
    """Set one absolute setpoint like the app; see the module."""
    refuse_in_hold(coordinator)
    if (down := cloud_down_error(coordinator)) is not None:
        raise down
    shown = _readings(coordinator)
    if not offered(shown, coordinator):
        raise _validation()
    inputs = tuple(item for item in shown.values() if item is not None)
    try:
        before_live = await coordinator.async_read_live(inputs)
    except PointTError as err:
        raise _failure(err) from err
    before = setpoints(before_live)
    if before is None or not offered(before_live, coordinator):
        raise _validation()
    requests = writes(setpoint, float(value), before)
    if not requests:
        return  # unchanged: nothing is sent
    context = context_of(coordinator)
    for path, new in requests:
        # Every value within the limits the gateway reports now, before
        # any request.
        try:
            validate_control_value(before_live[path], new, context)
        except WriteValidationError as err:
            raise _validation() from err
    wanted = target(setpoint, float(value), before)
    complete = True
    for index, (path, new) in enumerate(requests):
        try:
            await coordinator.async_write_control(
                path,
                new,
                _policy(path),  # type: ignore[arg-type]
            )
        except (
            WriteValidationError,
            WriteBusy,
            RateLimited,
            AuthenticationError,
        ) as err:
            if index == 0:
                raise _failure(err) from err  # nothing was sent
            complete = False
            break
        except WriteRefused as err:
            if index == 0:
                raise refused_error(err) from err  # refused: nothing changed
            complete = False
            break
        except WriteNotConfirmed, PointTError:
            complete = False
            break
        if coordinator.last_write_put_timed_out and index < len(requests) - 1:
            # No answer in time, confirmed by its read-back: the rest of the
            # requests is not sent. After the last request nothing is left
            # out, and the reading of all three values decides.
            complete = False
            break
    await _async_check(coordinator, inputs, before_live, before, wanted, complete)


async def _async_check(
    coordinator: BoschBuderusDataUpdateCoordinator,
    inputs: tuple[Resource, ...],
    before_live: Mapping[str, Resource],
    before: Setpoints,
    wanted: Setpoints,
    complete: bool,
) -> None:
    """Read the three values again and work the absolute setpoints out; when
    they are not the ones asked for, write back the values read before."""
    try:
        after_live = await coordinator.async_read_live(inputs)
    except PointTError as err:
        raise HomeAssistantError(
            translation_domain=DOMAIN, translation_key=UNCHECKED_KEY
        ) from err
    after = setpoints(after_live)
    if complete and after is not None and after.same_as(wanted):
        return
    restored = False
    for path in SETPOINT_PATHS:
        old = before_live[path]
        current = after_live.get(path)
        if current is not None and current.value == old.value:
            continue
        restored = True
        try:
            await coordinator.async_write_control(
                path,
                old.value,  # type: ignore[arg-type]
                _policy(path),  # type: ignore[arg-type]
            )
        except (PointTError, WriteBusy) as err:
            raise HomeAssistantError(
                translation_domain=DOMAIN, translation_key=RESTORE_KEY
            ) from err
    if not restored and not complete:
        # Not taken by the gateway: everything is as it was.
        raise HomeAssistantError(
            translation_domain=DOMAIN, translation_key="write_not_confirmed"
        )
    raise HomeAssistantError(translation_domain=DOMAIN, translation_key=MISMATCH_KEY)


def _validation() -> ServiceValidationError:
    return ServiceValidationError(
        translation_domain=DOMAIN, translation_key="write_validation_failed"
    )


def _failure(err: Exception) -> HomeAssistantError:
    """The usual message of a change that sent nothing."""
    key = (
        "write_busy"
        if isinstance(err, WriteBusy)
        else "write_rate_limited"
        if isinstance(err, RateLimited)
        else "write_authentication_failed"
        if isinstance(err, AuthenticationError)
        else "write_validation_failed"
        if isinstance(err, WriteValidationError)
        else "write_failed"
    )
    if key == "write_validation_failed":
        return ServiceValidationError(translation_domain=DOMAIN, translation_key=key)
    return HomeAssistantError(translation_domain=DOMAIN, translation_key=key)


class VariableTariffSetpointNumber(
    CoordinatorEntity["BoschBuderusDataUpdateCoordinator"], TemperatureNumber
):
    """One of the three heating setpoints of the variable tariff.

    In °F the step is shown as a temperature difference (0.5 °C is 0.9 °F)
    and a value goes to the nearest step of its range in °C."""

    _attr_has_entity_name = True
    _attr_entity_category = EntityCategory.CONFIG
    _attr_entity_registry_enabled_default = False
    _attr_device_class = NumberDeviceClass.TEMPERATURE
    _attr_native_unit_of_measurement = UnitOfTemperature.CELSIUS
    _attr_mode = NumberMode.BOX

    def __init__(
        self, coordinator: BoschBuderusDataUpdateCoordinator, setpoint: Setpoint
    ) -> None:
        super().__init__(coordinator)
        self.setpoint = setpoint
        self._attr_translation_key = TRANSLATION_KEYS[setpoint]
        self._attr_unique_id = (
            f"{coordinator.gateway.gateway_id}:{UNIQUE_SUFFIXES[setpoint]}"
        )

    @property
    def available(self) -> bool:
        readings = _readings(self.coordinator)
        return (
            cloud_usable(self.coordinator)
            and offered(readings, self.coordinator)
            and setpoints(readings) is not None
        )

    @property
    def native_value(self) -> float | None:
        current = setpoints(_readings(self.coordinator))
        return current.value(self.setpoint) if current is not None else None

    @property
    def native_min_value(self) -> float:
        bounds = limits(self.setpoint, _readings(self.coordinator))
        return bounds[0] if bounds is not None else super().native_min_value

    @property
    def native_max_value(self) -> float:
        bounds = limits(self.setpoint, _readings(self.coordinator))
        return bounds[1] if bounds is not None else super().native_max_value

    @property
    def native_step(self) -> float:
        resource = _readings(self.coordinator).get(_PATHS[self.setpoint])
        if resource is None:
            return STEP
        step = assess_control(resource, context_of(self.coordinator)).ui_step
        return step or STEP

    @property
    def device_info(self) -> DeviceInfo:
        return device_info_for_resource(self.coordinator, MID_PATH)

    async def async_set_native_value(self, value: float) -> None:
        await async_set_setpoint(self.coordinator, self.setpoint, value)


def track_variable_tariff_numbers(
    entry: DiscoveryLifecycle,
    coordinator: BoschBuderusDataUpdateCoordinator,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add the three numbers once the gateway reports all three paths as
    writable with their limits (or one of them is registered already)."""
    registry = er.async_get(coordinator.hass)
    gateway_id = coordinator.gateway.gateway_id
    for setpoint in Setpoint:
        unique_id = f"{gateway_id}:{UNIQUE_SUFFIXES[setpoint]}"

        def ready(unique_id: str = unique_id) -> bool:
            return (
                offered(_readings(coordinator), coordinator)
                or registry.async_get_entity_id("number", DOMAIN, unique_id) is not None
            )

        def create(
            setpoint: Setpoint = setpoint,
        ) -> VariableTariffSetpointNumber:
            return VariableTariffSetpointNumber(coordinator, setpoint)

        track_entity_once(entry, coordinator, async_add_entities, ready, create)
