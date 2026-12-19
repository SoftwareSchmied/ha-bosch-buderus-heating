"""Additional air-conditioner controls (PointT ``airConditioning``).

Extra functions as switches, the spot air direction and the active schedule
as selects, the switch-on/off timers as numbers, ending a temporary change of
the schedule as a button and the solar operation as a binary sensor (and,
where the unit reports it as writable, as a switch). The controls are
enabled by default (X67), except the solar operation, which locks modes of
the unit; each exists only when the unit reports its path as writable (and
names the function, where it lists them).
"""

from __future__ import annotations

import logging
import math
from collections.abc import Callable, Iterable
from functools import partial
from typing import Any

from homeassistant.components.binary_sensor import BinarySensorEntity
from homeassistant.components.button import ButtonEntity
from homeassistant.components.number import NumberDeviceClass, NumberEntity, NumberMode
from homeassistant.components.select import SelectEntity
from homeassistant.components.switch import SwitchEntity
from homeassistant.const import EntityCategory, UnitOfTime
from homeassistant.core import callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.entity import Entity
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .aircon import AIRCON_CONTEXT, AirconCoordinator
from .aircon_entity import (
    AirconEntity,
    invalid_command,
    options,
    track_aircon_entities,
)
from .aircon_policies import (
    ACTIVE_PROGRAM,
    ACTIVE_PROGRAM_POLICY,
    ADVANCED_FUNCTION_POLICIES,
    AIR_PURIFICATION_MODE,
    AIRCON_PV_POLICY,
    ECO_MODE,
    FULL_POWER_MODE,
    PV_ENABLE,
    QUICK_AIR_FLOWS,
    QUICK_AIR_FLOWS_POLICY,
    READ_PROGRAM_IDS,
    SCHEDULE_ENABLED,
    SCHEDULE_ENABLED_POLICY,
    SETBACK_MODE,
    SLEEP_MODE,
    TEMPORARY_SETTING,
    TEMPORARY_SETTING_POLICY,
    TIMER_OFF,
    TIMER_ON,
    TIMER_POLICY,
    TIMER_STEP_MIN,
)
from .const import DOMAIN
from .platform_scope import PlatformScope
from .unit_contracts import DURATION_UNITS
from .writes import EnumWritePolicy, assess_control

_LOGGER = logging.getLogger(__name__)

type Factory = tuple[str, Callable[[], Entity]]

QUICK_ORDER = (
    "off",
    "on",
    "topLeft",
    "topCenter",
    "topRight",
    "bottomLeft",
    "bottomCenter",
    "bottomRight",
)


def _key(path: str) -> str:
    return path.strip("/").replace("/", ":")


def _switch_translation(coordinator: AirconCoordinator, path: str) -> str:
    if path == SETBACK_MODE:
        # Sharp units heat to 10 °C, Midea units to 8 °C.
        return (
            "aircon_setback_10" if coordinator.system == "sharp" else "aircon_setback_8"
        )
    return {
        FULL_POWER_MODE: "aircon_full_power",
        SLEEP_MODE: "aircon_sleep",
        AIR_PURIFICATION_MODE: "aircon_air_purification",
        SCHEDULE_ENABLED: "aircon_schedule_enabled",
        PV_ENABLE: "aircon_solar_switch",
    }[path]


class AirconControl(AirconEntity):
    """A setting of the unit, enabled by default (X67)."""

    _attr_entity_category = EntityCategory.CONFIG

    def __init__(self, coordinator: AirconCoordinator, path: str) -> None:
        super().__init__(coordinator, _key(path))
        self._path = path

    @property
    def available(self) -> bool:
        return super().available and self.coordinator.control_ready(self._path)


class AirconSwitch(AirconControl, SwitchEntity):
    """An on/off function of the unit."""

    def __init__(
        self, coordinator: AirconCoordinator, path: str, policy: EnumWritePolicy
    ) -> None:
        super().__init__(coordinator, path)
        self._policy = policy
        self._attr_translation_key = _switch_translation(coordinator, path)
        # X67: the solar operation stays disabled (it locks modes).
        self._attr_entity_registry_enabled_default = path != PV_ENABLE

    @property
    def is_on(self) -> bool | None:
        value = self.coordinator.value(self._path)
        return {"on": True, "off": False}.get(str(value)) if value else None

    async def async_turn_on(self, **kwargs: Any) -> None:
        await self._write(self._path, "on", self._policy)

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self._write(self._path, "off", self._policy)


class AirconSelect(AirconControl, SelectEntity):
    """A choice from the reported options."""

    # The program can be long; it stays out of the recorder.
    _unrecorded_attributes = frozenset({"switch_points"})

    def __init__(
        self,
        coordinator: AirconCoordinator,
        path: str,
        policy: EnumWritePolicy,
        translation_key: str,
        order: Iterable[str] | None,
    ) -> None:
        super().__init__(coordinator, path)
        self._policy = policy
        self._order = tuple(order) if order is not None else None
        self._attr_translation_key = translation_key

    def _offered(self) -> dict[str, str]:
        return select_options(self.coordinator, self._path, self._order)

    @property
    def options(self) -> list[str]:
        return list(self._offered())

    @property
    def current_option(self) -> str | None:
        value = self.coordinator.value(self._path)
        return next(
            (key for key, token in self._offered().items() if token == value), None
        )

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        if self._path != ACTIVE_PROGRAM:
            return None
        points = self.coordinator.switch_points()
        return {"switch_points": points} if points is not None else None

    async def async_select_option(self, option: str) -> None:
        token = self._offered().get(option)
        if token is None:
            raise invalid_command()
        await self._write(self._path, token, self._policy)


def select_options(
    coordinator: AirconCoordinator, path: str, order: Iterable[str] | None
) -> dict[str, str]:
    """The options of a select: HA option -> wire.

    RAC-CHECK K5: the active program offers only the programs the apps show
    and the integration reads (program 1 and program 2) among those the unit
    offers. A program the unit reports as active outside them, but among its
    offered values, is kept as an option so that the select shows it; a
    reported value outside the unit's offered values shows no option, as
    before."""
    offered = options(coordinator, path, order)
    if path != ACTIVE_PROGRAM:
        return offered
    active = coordinator.value(path)
    return {
        key: token
        for key, token in offered.items()
        if token in READ_PROGRAM_IDS or token == active
    }


def timer_valid(coordinator: AirconCoordinator, path: str) -> bool:
    """A usable timer: minutes (RAC-D10: like the apps, also without a unit),
    a minimum of at least 0 and room for at least one step."""
    resource = coordinator.resource(path)
    if resource is None or not coordinator.control_ready(path):
        return False
    minimum, maximum = resource.metadata.minimum, resource.metadata.maximum
    unit = resource.metadata.unit
    return (
        (unit in (None, "") or DURATION_UNITS.get(unit or "") == "min")
        and minimum is not None
        and maximum is not None
        and minimum >= 0
        and maximum - minimum >= TIMER_STEP_MIN
    )


class AirconTimer(AirconControl, NumberEntity):
    """Minutes until the unit switches on or off; 0 stops the timer."""

    _attr_device_class = NumberDeviceClass.DURATION
    _attr_native_unit_of_measurement = UnitOfTime.MINUTES
    _attr_native_min_value = 0.0
    _attr_mode = NumberMode.BOX

    def __init__(self, coordinator: AirconCoordinator, path: str) -> None:
        super().__init__(coordinator, path)
        self._attr_translation_key = (
            "aircon_timer_on" if path == TIMER_ON else "aircon_timer_off"
        )

    @property
    def available(self) -> bool:
        return super().available and timer_valid(self.coordinator, self._path)

    @property
    def native_max_value(self) -> float:
        resource = self.coordinator.resource(self._path)
        maximum = resource.metadata.maximum if resource is not None else None
        return maximum if maximum is not None else TIMER_STEP_MIN

    @property
    def native_step(self) -> float:
        """30 minutes from 0 (0 stops the timer). The unit counts its 30-minute
        grid from its minimum: a minimum off that grid (such as 15) gets the
        largest step that reaches both 0 and every value of the unit."""
        resource = self.coordinator.resource(self._path)
        minimum = resource.metadata.minimum if resource is not None else None
        if (
            minimum is None
            or isinstance(minimum, bool)
            or not math.isfinite(minimum)
            or minimum <= 0
        ):
            return TIMER_STEP_MIN
        if not float(minimum).is_integer() or not float(TIMER_STEP_MIN).is_integer():
            return 1.0
        return float(math.gcd(int(TIMER_STEP_MIN), int(minimum)))

    @property
    def native_value(self) -> float | None:
        value = self.coordinator.value(self._path)
        if isinstance(value, bool) or not isinstance(value, int | float):
            return None
        return float(value)

    async def async_set_native_value(self, value: float) -> None:
        if not timer_valid(self.coordinator, self._path):
            raise invalid_command()
        await self._write(self._path, value, TIMER_POLICY)


class AirconEndTemporary(AirconControl, ButtonEntity):
    """End a manual change made while the schedule runs (sends ``off``)."""

    _attr_translation_key = "aircon_end_temporary"

    def __init__(self, coordinator: AirconCoordinator) -> None:
        super().__init__(coordinator, TEMPORARY_SETTING)

    async def async_press(self) -> None:
        await self._write(TEMPORARY_SETTING, "off", TEMPORARY_SETTING_POLICY)


class AirconSolarOperation(AirconEntity, BinarySensorEntity):
    """Whether the unit runs in solar operation (read only)."""

    _attr_translation_key = "aircon_solar_operation"
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_entity_registry_enabled_default = False

    def __init__(self, coordinator: AirconCoordinator) -> None:
        super().__init__(coordinator, _key(PV_ENABLE))

    @property
    def available(self) -> bool:
        return super().available and self.coordinator.resource(PV_ENABLE) is not None

    @property
    def is_on(self) -> bool | None:
        return {"on": True, "off": False}.get(str(self.coordinator.value(PV_ENABLE)))


def _switches(coordinator: AirconCoordinator) -> Iterable[Factory]:
    policies = {
        **{
            path: policy
            for path, policy in ADVANCED_FUNCTION_POLICIES.items()
            # Eco is the preset of the climate entity.
            if path != ECO_MODE
        },
        SCHEDULE_ENABLED: SCHEDULE_ENABLED_POLICY,
        # P17.7: solar operation (the binary sensor stays).
        PV_ENABLE: AIRCON_PV_POLICY,
    }
    for path, policy in policies.items():
        resource = coordinator.resource(path)
        if (
            resource is not None
            and coordinator.control_ready(path)
            and assess_control(resource, AIRCON_CONTEXT).supports_switch
        ):
            yield _key(path), partial(AirconSwitch, coordinator, path, policy)


def read_programs_offered(coordinator: AirconCoordinator) -> int:
    """How many of program 1 and program 2 the unit offers as its active
    program (0 while the control is not current and writable)."""
    return sum(
        token in READ_PROGRAM_IDS
        for token in options(coordinator, ACTIVE_PROGRAM).values()
    )


def _select_offered(
    coordinator: AirconCoordinator, path: str, order: Iterable[str] | None
) -> bool:
    if path == ACTIVE_PROGRAM:
        # A program 3 to 9 active now does not count: the select would keep
        # a single option once the unit switches to program 1 or 2.
        return read_programs_offered(coordinator) >= 2
    return len(select_options(coordinator, path, order)) >= 2


def _selects(coordinator: AirconCoordinator) -> Iterable[Factory]:
    for path, policy, key, order in (
        (QUICK_AIR_FLOWS, QUICK_AIR_FLOWS_POLICY, "aircon_quick_air_flow", QUICK_ORDER),
        (ACTIVE_PROGRAM, ACTIVE_PROGRAM_POLICY, "aircon_active_schedule", None),
    ):
        if _select_offered(coordinator, path, order):
            yield (
                _key(path),
                partial(AirconSelect, coordinator, path, policy, key, order),
            )


def _timers(coordinator: AirconCoordinator) -> Iterable[Factory]:
    for path in (TIMER_ON, TIMER_OFF):
        if timer_valid(coordinator, path):
            yield _key(path), partial(AirconTimer, coordinator, path)


def _buttons(coordinator: AirconCoordinator) -> Iterable[Factory]:
    if coordinator.control_ready(TEMPORARY_SETTING):
        yield _key(TEMPORARY_SETTING), lambda: AirconEndTemporary(coordinator)


def _binary_sensors(coordinator: AirconCoordinator) -> Iterable[Factory]:
    if coordinator.resource(PV_ENABLE) is not None:
        yield _key(PV_ENABLE), lambda: AirconSolarOperation(coordinator)


def _tracker(
    build: Callable[[AirconCoordinator], Iterable[Factory]],
) -> Callable[[PlatformScope, AddConfigEntryEntitiesCallback], None]:
    def track(
        scope: PlatformScope, async_add_entities: AddConfigEntryEntitiesCallback
    ) -> None:
        track_aircon_entities(scope, async_add_entities, build)

    return track


track_aircon_switches = _tracker(_switches)


@callback
def remove_single_program_select(scope: PlatformScope) -> int:
    """#187: remove the *Active schedule* select an earlier version created
    for a unit that offers fewer than two of program 1 and program 2.

    Such a unit gets no select any more, so the entry would stay as an entity
    that is no longer provided. It goes only while the unit's active program
    is a current, writable control (so a unit not read yet keeps it), only
    this integration's entry of that config entry and gateway, found by its
    unique ID, and never one the user customised or gave an entity ID of
    their own: the same rule as for the schedule sensors of programs 3 to 9.
    Returns the number of entries removed.
    """
    from . import _user_customised
    from .given_entity_ids import entity_id_given

    removed = 0
    for coordinator in scope.aircons:
        entry = coordinator.config_entry
        if (
            entry is None
            or not options(coordinator, ACTIVE_PROGRAM)
            or read_programs_offered(coordinator) >= 2
        ):
            continue
        hass = coordinator.hass
        registry = er.async_get(hass)
        entity_id = registry.async_get_entity_id(
            "select",
            DOMAIN,
            f"{coordinator.gateway.gateway_id}:{_key(ACTIVE_PROGRAM)}",
        )
        found = registry.async_get(entity_id) if entity_id is not None else None
        if (
            found is None
            or found.config_entry_id != entry.entry_id
            or _user_customised(found)
            or not entity_id_given(hass, registry, found)
        ):
            continue
        registry.async_remove(found.entity_id)
        removed += 1
    if removed:
        _LOGGER.info(
            "Removed %d air conditioner active schedule selects; the unit "
            "offers fewer than two of program 1 and program 2",
            removed,
        )
    return removed


def track_aircon_selects(
    scope: PlatformScope, async_add_entities: AddConfigEntryEntitiesCallback
) -> None:
    """Add the selects; once per setup, before that, remove an *Active
    schedule* select the unit no longer gets (``remove_single_program_select``).
    A failure there never stops the selects."""
    try:
        remove_single_program_select(scope)
    except Exception:  # a cleanup never stops the selects
        _LOGGER.debug("Active schedule select not removed", exc_info=True)
    track_aircon_entities(scope, async_add_entities, _selects)


track_aircon_numbers = _tracker(_timers)
track_aircon_buttons = _tracker(_buttons)
track_aircon_binary_sensors = _tracker(_binary_sensors)
