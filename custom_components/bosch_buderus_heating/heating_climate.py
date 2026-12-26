"""Heating-circuit climate entities using the existing PointT write contracts.

``heat`` is the mode ``manual``, whose target is ``manualRoomSetpoint``. In
the mode ``auto`` the program sets the target; a circuit that offers a
writable ``temporaryRoomSetpoint`` takes a target there for now, and a clear
button ends it again (the value -1; when
the advertised limits leave -1 out, the button is created disabled). A
reading of 0 or more is an active temporary setpoint, a negative one none. A
room controller's zones have climates of their own (``rrc_climate``); their
circuits get none here. The temporary setpoint is expected, untested on a
real device.

Every write of a climate or its clear button reads the circuit's
``controlType`` again on the gateway, together with the mode and the heating
context, right before its one request; a change since it was shown refuses
the write unsent.

P91: a circuit whose mode offers no "off" but whose summer/winter switching
(``suWiSwitchMode``) is writable with "off" is switched off there; heat or
auto write the previous value of the switching back (``circuit_switch_off``).
Expected, untested on a real device.
"""

from __future__ import annotations

import math
import re
from collections.abc import Mapping
from dataclasses import dataclass, replace
from typing import Any, Final

from homeassistant.components.button import ButtonEntity
from homeassistant.components.climate import ClimateEntity
from homeassistant.components.climate.const import (
    ATTR_HVAC_MODE,
    PRESET_BOOST,
    PRESET_NONE,
    HVACAction,
    HVACMode,
)
from homeassistant.components.climate.const import ClimateEntityFeature as Feature
from homeassistant.const import ATTR_ENTITY_ID, ATTR_TEMPERATURE, UnitOfTemperature
from homeassistant.core import callback
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity import EntityDescription
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.restore_state import (
    ExtraStoredData,
    RestoredExtraData,
    RestoreEntity,
)
from homeassistant.helpers.temperature import display_temp
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from homeassistant.util import dt as dt_util
from homeassistant.util.unit_conversion import (
    TemperatureConverter,
    TemperatureDeltaConverter,
)

from . import circuit_controls, circuit_switch_off, rrc, setpoint_off
from .capabilities import offers
from .circuit_controls import (
    COOLING_LEVEL_POLICY,
    COOLING_SETPOINT_POLICY,
    SUMMER_WINTER_MODE_POLICY,
    display_minimum,
)
from .const import DOMAIN
from .control import (
    HeldCapabilities,
    async_set_control,
    cloud_down_error,
    track_control_entities,
)
from .coordinator import BoschBuderusDataUpdateCoordinator, Freshness
from .derived_activity import (
    COOLING_SEASON,
    HEATING_SEASON,
    IDLE_SEASON,
    circuit_activity,
    circuit_input_paths,
    circuit_season,
)
from .device import device_info_for_resource, grouped_entity_name
from .entity_resources import fresh_resource, temperature
from .ha_compat import temperature_members, temperature_unit
from .hc_controls_extra import (
    BOOST_MODE_POLICY,
    COOLING_MODE_POLICY,
    plant_has_heat_pump,
)
from .held_readings import local_control_snapshot
from .i18n import localize
from .legacy_holidays import SYSTEM_INFO_PATH, icom_components
from .numbers import snap_to_grid
from .platform_scope import DiscoveryLifecycle
from .pointt import Resource, ResourceMetadata
from .pointt.models import JsonScalar
from .tbso_hours import status_known as tariff_status_known
from .tbso_policy import switches_off_first
from .unit_contracts import TEMPERATURE_UNITS, canonical_unit
from .variable_tariff import (
    TARIFF_ACTIVE_KEY,
    TARIFF_ENABLE_PATH,
    TARIFF_LOCK,
    tariff_enabled,
    tariff_locks_write,
)
from .write_policies import ValueCheck
from .write_service import blocked_error, off_blocked
from .writes import (
    HEATING_CIRCUIT_OPERATION_MODE_POLICY,
    HEATING_CIRCUIT_TEMPORARY_SETPOINT_POLICY,
    TEMPORARY_SETPOINT_CLEAR_VALUE,
    ControlContext,
    NumberWritePolicy,
    assess_control,
    context_of,
    number_policy_for_resource,
    sentinel_outside_limits,
)

_MODE_PATH = re.compile(r"^(/heatingCircuits/[^/]+)/operationMode$")
_TEMPORARY_PATH = re.compile(r"^(/heatingCircuits/[^/]+)/temporaryRoomSetpoint$")
TEMPORARY = "temporaryRoomSetpoint"
# The value that ends a temporary setpoint; within the advertised limits it
# must lie on their grid, outside them it is written all the same.
CLEAR_VALUE = TEMPORARY_SETPOINT_CLEAR_VALUE
_SERVICE_KEYS = frozenset(
    {ATTR_TEMPERATURE, ATTR_ENTITY_ID, "device_id", "area_id", "floor_id", "label_id"}
)
_MODES = {"off": HVACMode.OFF, "manual": HVACMode.HEAT, "auto": HVACMode.AUTO}
# P10.1: the modes of the cooling side (``cooling/operationMode``).
_COOL_MODES = {"off": HVACMode.OFF, "manual": HVACMode.COOL, "auto": HVACMode.AUTO}
# The sides of a circuit the climate shows.
HEAT_SIDE = "heating"
COOL_SIDE = "cooling"
# The central season switching only guards a write: a reading that is not
# valid, or a value that is not known, leaves the season unclear. Its
# cooling values lock nothing; the circuit's own pair decides.
_SEASON_OPTIMIZERS = (
    ("/system/seasonOptimizer/mode", {"off", "automatic", "forcedHeat", "forcedCool"}),
    (
        "/system/globalSeasonOptimizer/currentMode",
        {"off", "heating", "cooling", "automatic", "forcedHeat", "forcedCool"},
    ),
)
# P11.1: the settings a change of each side writes; the tariff optimisation
# locks a side while it locks one of them (``tariff_locks_write``).
_SIDE_WRITES: Final = {
    HEAT_SIDE: ("operationMode", "manualRoomSetpoint", "temporaryRoomSetpoint"),
    COOL_SIDE: (
        "cooling/operationMode",
        "cooling/roomTempSetpoint",
        "cooling/temperatureLevels/on",
    ),
}
# P04-F1: the boost of a circuit, the preset "boost" of its climate.
_BOOST: Final = "boostMode"
_BOOST_VALUES: Final = ("on", "off")
# ``cooling/controlType`` without room temperature control: no cooling target.
_COOLING_CONSTANT = "constant"
# U-26: the restored data of an iCom circuit switched off with 0.
_LAST_MANUAL = "last_manual_setpoint"
# X94: the restored mode each side had before it was switched off.
_LAST_ON = "last_on_modes"
# X94: the mode ``climate.turn_on`` takes without a known last one.
_TURN_ON_ORDER = (HVACMode.AUTO, HVACMode.HEAT, HVACMode.COOL)
# A circuit with this control type is not controlled here; the climate then
# only shows it (expected, untested on a real device).
_READ_ONLY_CONTROL_TYPES = frozenset({"constants"})


def _off_check(base: ValueCheck | None) -> ValueCheck:
    """The rule of an off command: ``setpoint_off.icom_off_check``, then the
    rule of the setpoint's own policy (``base``)."""

    def check(
        resource: Resource, value: JsonScalar, readings: Mapping[str, Resource]
    ) -> str | None:
        return setpoint_off.icom_off_check(resource, value, readings) or (
            base(resource, value, readings) if base is not None else None
        )

    return check


def _restored_on_modes(stored: object) -> dict[str, HVACMode]:
    """X94: the restored modes other than off by side; anything else is
    left out."""
    if not isinstance(stored, Mapping):
        return {}
    modes: dict[str, HVACMode] = {}
    for side, value in stored.items():
        if side not in (HEAT_SIDE, COOL_SIDE) or not isinstance(value, str):
            continue
        try:
            mode = HVACMode(value)
        except ValueError:
            continue
        if mode != HVACMode.OFF:
            modes[side] = mode
    return modes


# P10.3: the off commands of an iCom circuit without the mode "off": the
# setpoint 0 of its current mode, past the limits, the grid and the floor of
# a temporary setpoint, while the rule of the write allows it. Only the
# climate writes them; the setpoint's own control never sends 0.
OFF_MANUAL_POLICY: Final = replace(
    circuit_controls.MANUAL_SETPOINT_POLICY,
    off_value=setpoint_off.ICOM_OFF_VALUE,
    command_of=circuit_controls.MANUAL_SETPOINT_POLICY,
    value_check=_off_check(circuit_controls.MANUAL_SETPOINT_POLICY.value_check),
)
OFF_TEMPORARY_POLICY: Final = replace(
    HEATING_CIRCUIT_TEMPORARY_SETPOINT_POLICY,
    off_value=setpoint_off.ICOM_OFF_VALUE,
    command_of=HEATING_CIRCUIT_TEMPORARY_SETPOINT_POLICY,
    value_check=_off_check(None),
)
# Neither a temporary target nor its clearing with these control types;
# such settings of a circuit run by a room controller (ISRC) are locked.
_NO_TEMPORARY_CONTROL_TYPES = frozenset({"constants", "ISRC"})


@dataclass(frozen=True, slots=True)
class CircuitView:
    """What the climate shows of a circuit now and why it is locked.

    ``season``: the circuit's season (None: unclear); ``guards``: the season
    readings a write reads again; ``side``: the side shown; ``lock``: why no
    change is offered (``season``, ``mode``), else None.
    """

    season: str | None
    guards: tuple[Resource, ...]
    side: str
    lock: str | None


def track_heating_climates(
    entry: DiscoveryLifecycle,
    coordinator: BoschBuderusDataUpdateCoordinator,
    add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    seen: set[str] = set()

    @callback
    def discover() -> None:
        additions = []
        # W1: an RRC controller with zone climates is controlled per zone;
        # its heating circuit gets no second climate entity.
        rrc_zones = context_of(coordinator).rrc_plant and bool(
            rrc.climate_roots(coordinator.data or {})
        )
        for path in coordinator.data or {}:
            match = _MODE_PATH.fullmatch(path)
            if match is None or match[1] in seen or rrc_zones:
                continue
            entity = HeatingCircuitClimate(coordinator, match[1])
            if not entity.available and not _registered(coordinator, entity):
                if path not in coordinator.stored_resources():
                    continue
                # Started with the stored inventory (P47): add it unavailable,
                # but only if a normal start with these values would add it.
                with coordinator.stored_as_fresh():
                    if not entity.available:
                        continue
            seen.add(match[1])
            additions.append(entity)
        if additions:
            add_entities(additions)

    entry.async_on_unload(coordinator.async_add_listener(discover))
    discover()


def _registered(
    coordinator: BoschBuderusDataUpdateCoordinator, entity: HeatingCircuitClimate
) -> bool:
    """C70: whether this climate already has a registry entry of this entry.

    Without a readable mode the climate is unavailable. A registered one is
    still added, unavailable, so that it does not appear as no longer
    provided after a restart. A cooling or unclear season no longer hides
    it: it is shown, only its changes are locked.
    """
    registry = er.async_get(coordinator.hass)
    entity_id = registry.async_get_entity_id("climate", DOMAIN, entity.unique_id or "")
    registered = registry.async_get(entity_id) if entity_id is not None else None
    config_entry = getattr(coordinator, "config_entry", None)
    return (
        registered is not None
        and config_entry is not None
        and registered.config_entry_id == config_entry.entry_id
    )


@temperature_members
class HeatingCircuitClimate(
    HeldCapabilities,
    CoordinatorEntity[BoschBuderusDataUpdateCoordinator],
    ClimateEntity,
    RestoreEntity,
):
    """Combine the circuit's own mode, target and optional room measurement.

    O101: shown like the sensors, while each reading is within its validity
    limit; changes still need current readings of a ready cloud.

    P10.1: the side shown follows the circuit's season (``circuit_season``).
    While a circuit of a K30/K40 cools and reports a cooling mode, the
    climate shows and changes its cooling side; without one the heating side
    stays controllable. An iCom circuit only shows its cooling side.
    """

    _attr_has_entity_name = True
    _attr_native_temperature_unit = UnitOfTemperature.CELSIUS
    _attr_precision = 0.1
    _enable_turn_on_off_backwards_compatibility = False
    # U-26: the last manual setpoint other than 0 of an iCom circuit.
    _last_manual: float | None = None
    # X94: the last mode other than off of each side, for turn_on.
    _last_on: dict[str, HVACMode] | None = None
    # P91: the last value of the summer/winter switching that switched the
    # circuit on (``circuit_switch_off``).
    _last_switch: str | None = None
    # P10.6: whether a listed zone belongs to the circuit, as last known.
    _zoned_last = False

    def __init__(
        self, coordinator: BoschBuderusDataUpdateCoordinator, root: str
    ) -> None:
        super().__init__(coordinator)
        self.root = root
        key = root.strip("/").replace("/", ":")
        self._attr_unique_id = f"{coordinator.gateway.gateway_id}:{key}:climate"
        self._attr_name = grouped_entity_name(
            coordinator, root + "/operationMode", ""
        ).rstrip(" \N{EN DASH}")
        # The readings the calculated action combines and the boost of the
        # preset (entity use).
        self.extra_resource_paths = (
            *circuit_input_paths(coordinator, root),
            root + "/" + _BOOST,
            # P91: the switching that may switch the circuit off (never on
            # an iCom gateway).
            *(
                ()
                if context_of(coordinator).icom
                else (root + "/" + circuit_switch_off.SWITCH_LEAF,)
            ),
        )

    def _resource(self, suffix: str, *, strict: bool = False) -> Resource | None:
        """A reading within its validity limit; ``strict`` for a change.

        A change compares its readings with the cloud's current ones, so it
        keeps the strict rule: a fresh reading of a successful cloud cycle.
        """
        path = self.root + "/" + suffix
        if strict:
            return fresh_resource(self.coordinator, path)
        return valid_resource(self.coordinator, path)

    @property
    def _icom(self) -> bool:
        return context_of(self.coordinator).icom

    @property
    def _mode(self) -> Resource | None:
        return self._checked_mode(strict=False)

    @property
    def _shown_mode(self) -> Resource | None:
        """The mode reading as shown, apart from any right to change it.

        Any text of a valid reading of this circuit's mode; a value without a
        known mode shows no mode. A mode that is not writable, not advertised
        or not known, or a cooling or unclear season, only locks the changes
        (``_locked``); every change still uses ``_checked_mode``.
        """
        resource = self._resource("operationMode")
        if (
            resource is None
            or resource.metadata.resource_type != "stringValue"
            or resource.references
            or not isinstance(resource.value, str)
            or not resource.value.strip()
            or assess_control(resource, context_of(self.coordinator)).policy
            is not HEATING_CIRCUIT_OPERATION_MODE_POLICY
        ):
            return None
        return resource

    @property
    def _locked(self) -> str | None:
        """Why the climate is only shown now (``_lock_reason``), else None."""
        return self._lock_reason(self._view(strict=False))

    def _lock_reason(self, view: CircuitView) -> str | None:
        """The one place that decides why no change is offered: ``season``
        while the season is unclear, or while an iCom circuit cools (its
        changes stay with the controller); ``mode`` while the mode of the side
        shown cannot be changed (not writable, not advertised, not known);
        None when changes are possible. Further reasons go here. The tariff
        optimisation locks only the setpoint (``_setpoint_lock``): a new
        operating mode switches it off first (R-30)."""
        if view.lock is not None:
            return view.lock
        return None

    def _setpoint_lock(self, view: CircuitView) -> str | None:
        """R-30: ``tbso`` while the tariff optimisation of an iCom gateway is
        on and the current hour has a known tariff status
        (``tbso_hours.status_known``, like the older apps), for a side whose
        setpoint writes it locks (``tariff_locks_write``: the heating side,
        never the cooling side); else None."""
        if (
            self._tariff_locks(view.side)
            and self._tariff_optimisation_on()
            and tariff_status_known(self.coordinator)
        ):
            return TARIFF_LOCK
        return None

    def _tariff_locks(self, side: str) -> bool:
        """P11.1: whether the tariff optimisation locks a setpoint write of
        this side (an operating mode switches it off first instead)."""
        return any(
            tariff_locks_write(path) and not switches_off_first(path)
            for path in (f"{self.root}/{suffix}" for suffix in _SIDE_WRITES[side])
        )

    def _tariff_optimisation_on(self) -> bool:
        """P11.1: the iCom gateway reports its tariff optimisation as on (the
        last valid reading; each write reads it again with its guards)."""
        return (
            self._icom
            and TARIFF_ENABLE_PATH in self.coordinator.resources
            and tariff_enabled(valid_resource(self.coordinator, TARIFF_ENABLE_PATH))
            is True
        )

    def _checked_mode(self, *, strict: bool) -> Resource | None:
        resource = self._resource("operationMode", strict=strict)
        if resource is None:
            return None
        assessment = assess_control(resource, context_of(self.coordinator))
        return (
            resource
            if (
                assessment.eligible
                and assessment.policy is HEATING_CIRCUIT_OPERATION_MODE_POLICY
                and assessment.current_value_issue is None
                and isinstance(resource.value, str)
                and resource.value in _MODES
            )
            else None
        )

    def _season(self, *, strict: bool) -> tuple[str | None, tuple[Resource, ...]]:
        """The circuit's season and the readings it comes from; (None, ())
        while a reported season reading is not valid or not known."""
        values: dict[str, object] = {}
        conditions: list[Resource] = []
        readings = [
            (self.root + "/heatCoolMode", None),
            (self.root + "/currentSuWiMode", None),
            *_SEASON_OPTIMIZERS,
        ]
        for path, allowed in readings:
            if path not in (self.coordinator.data or {}):
                continue
            resource = (
                fresh_resource(self.coordinator, path)
                if strict
                else valid_resource(self.coordinator, path)
            )
            if (
                resource is None
                or resource.metadata.resource_type != "stringValue"
                or resource.metadata.unit not in (None, "")
                or resource.references
                or not isinstance(resource.value, str)
                or (allowed is not None and resource.value not in allowed)
            ):
                return None, ()
            values[path] = resource.value
            conditions.append(resource)
        season = circuit_season(
            values.get(self.root + "/currentSuWiMode"),
            values.get(self.root + "/heatCoolMode"),
            icom=self._icom,
        )
        return season, tuple(conditions) if season is not None else ()

    def _checked_context(self, *, strict: bool) -> tuple[Resource, ...] | None:
        """The season readings while the circuit heats or idles (a heating
        context), else None."""
        season, conditions = self._season(strict=strict)
        return conditions if season in (HEATING_SEASON, IDLE_SEASON) else None

    def _view(self, *, strict: bool) -> CircuitView:
        season, guards = self._season(strict=strict)
        if season is None:
            return CircuitView(None, (), HEAT_SIDE, "season")
        if season == COOLING_SEASON:
            cooling = self._cooling_mode(strict=strict)
            # A reported cooling mode without a current, known reading keeps
            # the cooling side, locked; the heating side is never offered
            # in its place.
            reported = self.root + "/cooling/operationMode" in (
                self.coordinator.data or {}
            )
            if self._mid_manual(strict=strict):
                # L-11: a MID controller cools in the mode manual.
                return CircuitView(season, guards, COOL_SIDE, None)
            if cooling is not None or reported:
                lock = (
                    "season"
                    if self._icom
                    else None
                    if cooling is not None and self._cooling_mode_writable(cooling)
                    else "mode"
                )
                return CircuitView(season, guards, COOL_SIDE, lock)
            if self._icom:
                return CircuitView(season, guards, HEAT_SIDE, "season")
        if season == IDLE_SEASON and self._mid_idle_cooling(strict=strict):
            # L-11: an idle MID circuit that supports cooling only.
            if self._mid_manual(strict=strict):
                return CircuitView(season, guards, COOL_SIDE, None)
            cooling = self._cooling_mode(strict=strict)
            lock = (
                None
                if cooling is not None and self._cooling_mode_writable(cooling)
                else "mode"
            )
            return CircuitView(season, guards, COOL_SIDE, lock)
        lock = None if self._checked_mode(strict=strict) is not None else "mode"
        return CircuitView(season, guards, HEAT_SIDE, lock)

    # The cooling side (P10.1) ---------------------------------------------

    def _mid(self) -> bool:
        """L-11: the system's component list names a MID controller (158).

        The list (a reading with values) counts while it is shown, like the
        controller profile of the write context."""
        shown = self.coordinator.display_snapshot(SYSTEM_INFO_PATH)
        resource = shown.resource if shown is not None and shown.available else None
        return icom_components(resource).mid

    def _mid_manual(self, *, strict: bool) -> bool:
        """L-11 (expected, untested): on a MID system a missing or invalid
        cooling mode counts as manual; the cooling setpoint is then the
        target, and the mode itself is not written. A cooling mode the
        gateway reports that is only not current now (a failed or paused
        read) is no missing one: the cooling side stays locked."""
        if not self._mid() or self._cooling_mode_reading(strict=strict) is not None:
            return False
        path = self.root + "/cooling/operationMode"
        return (
            path not in (self.coordinator.data or {})
            or self._resource("cooling/operationMode", strict=strict) is not None
        )

    def _mid_idle_cooling(self, *, strict: bool) -> bool:
        """L-11: an idle MID circuit shows its cooling side while it supports
        cooling only (``heatCoolMode`` cool); heat or heat and cool keep the
        heating side."""
        if not self._mid():
            return False
        support = self._resource("heatCoolMode", strict=strict)
        value = support.value if support is not None else None
        return isinstance(value, str) and value.strip().casefold() == "cool"

    def _cooling_mode(self, *, strict: bool) -> Resource | None:
        """A valid reading of the cooling mode with a known value; L-11 on a
        MID system without one, the mode manual (a reading of its own,
        never written)."""
        found = self._cooling_mode_reading(strict=strict)
        if found is None and self._mid_manual(strict=strict):
            return Resource(
                path=self.root + "/cooling/operationMode",
                value="manual",
                has_value=True,
                metadata=ResourceMetadata(resource_type="stringValue"),
            )
        return found

    def _cooling_mode_reading(self, *, strict: bool) -> Resource | None:
        """A valid reading of the cooling mode with a known value."""
        resource = self._resource("cooling/operationMode", strict=strict)
        if (
            resource is None
            or resource.metadata.resource_type != "stringValue"
            or resource.references
            # A value of another shape (a list, an object) is no mode.
            or not isinstance(resource.value, str)
            or resource.value not in _COOL_MODES
        ):
            return None
        return resource

    def _cooling_mode_writable(self, resource: Resource) -> bool:
        assessment = assess_control(resource, context_of(self.coordinator))
        return (
            assessment.eligible
            and assessment.policy is COOLING_MODE_POLICY
            and assessment.current_value_issue is None
        )

    def _cooling_constant(self, *, strict: bool) -> bool:
        """``cooling/controlType`` ``constant``: cooling without room temperature
        control, no target. Any other or no value counts as with it. S-04: in
        any letter case and without surrounding spaces, like the app."""
        resource = self._resource("cooling/controlType", strict=strict)
        return (
            resource is not None
            and isinstance(resource.value, str)
            and resource.value.strip().casefold() == _COOLING_CONSTANT
        )

    def _cooling_target(
        self, *, strict: bool
    ) -> tuple[Resource, NumberWritePolicy | None] | None:
        """The cooling target of the current cooling mode and its policy
        (None: shown only): the cooling setpoint in the mode manual with room
        temperature control, the cooling level in the mode auto; none
        otherwise."""
        mode = self._cooling_mode(strict=strict)
        if mode is None:
            return None
        if mode.value == "manual" and not self._cooling_constant(strict=strict):
            resource = self._resource("cooling/roomTempSetpoint", strict=strict)
        elif mode.value == "auto":
            resource = self._resource("cooling/temperatureLevels/on", strict=strict)
        else:
            return None
        if resource is None:
            return None
        policy = number_policy_for_resource(resource, context_of(self.coordinator))
        if policy not in (COOLING_SETPOINT_POLICY, COOLING_LEVEL_POLICY):
            policy = None
        return resource, policy

    def _cooling_guard(self) -> tuple[Resource, ...] | None:
        """The cooling control type as a guard of a cooling write."""
        return self._reported_guard("cooling/controlType")

    # Display ----------------------------------------------------------------

    @property
    def available(self) -> bool:
        return self._shown_mode is not None

    @property
    def hvac_mode(self) -> HVACMode | None:
        mode = self._shown_mode
        if mode is None or not isinstance(mode.value, str):
            return None
        if self._view(strict=False).side == COOL_SIDE:
            cooling = self._cooling_mode(strict=False)
            return _COOL_MODES.get(str(cooling.value)) if cooling else None
        if (
            self._icom_off_now(mode, strict=False)
            or self._switch_off_now(mode, strict=False) is not None
            or self._status_off_shown()
        ):
            return HVACMode.OFF
        if self._switch_unsettled(mode):
            # P91: whether the circuit is off is not known now.
            return None
        return _MODES.get(mode.value.strip().lower())

    @property
    def hvac_action(self) -> HVACAction | None:
        """Calculated from the plant's readings; none without its inputs."""
        if not self.available:
            return None
        action = circuit_activity(self.coordinator, self.root).value
        return HVACAction(action) if action is not None else None

    def _read_only_control(
        self,
        *,
        strict: bool = False,
        types: frozenset[str] = _READ_ONLY_CONTROL_TYPES,
    ) -> bool:
        """The circuit reports a control type without control (``types``), or
        one that hands its control elsewhere: ``external``/``two_zone`` on a
        heat pump (P10.5), ``ISRC`` with a listed zone (P10.6).

        Without a current reading the last known value decides, so the lock
        never ends without a reading that ends it (a stale or failed reading
        of ``controlType`` keeps a circuit read-only).
        """
        value = self._control_type(strict=strict)
        if value is None:
            return False
        # A value of another shape (a list, an object) names no control type.
        return (isinstance(value, str) and value in types) or self._hands_over(value)

    def _control_type(self, *, strict: bool = False) -> object:
        """The circuit's control type: a valid reading, else the last known
        value (None without one)."""
        resource = self._resource("controlType", strict=strict)
        if resource is not None:
            return resource.value
        path = self.root + "/controlType"
        snapshot = (self.coordinator.data or {}).get(path)
        last = (
            snapshot.resource
            if snapshot is not None
            else self.coordinator.resources.get(path)
        )
        if last is None or not last.has_value:
            return None
        return last.value

    def _status_off_shown(self) -> bool:
        """With the control type ``constants`` or ``ISRC`` (left out of P91) the
        climate shows off, for display only, while the plant reports the
        circuit's status (``currentSuWiMode``) as ``off``, as the apps show such
        a circuit idle whatever its control type. The setting of the
        switching does not decide; nothing is offered or written for it.
        Never on an iCom gateway (its off is the setpoint 0, P10.3)."""
        control_type = self._control_type()
        # A value of another shape (a list, an object) names no control type.
        if (
            self._icom
            or not isinstance(control_type, str)
            or control_type not in _NO_TEMPORARY_CONTROL_TYPES
        ):
            return False
        status = self._resource("currentSuWiMode")
        return (
            status is not None
            and status.metadata.resource_type == "stringValue"
            and status.value == "off"
        )

    def _status_off_only(self) -> bool:
        """Off for display only (``_status_off_shown``) on the heating side:
        the circuit's own mode is not off. A circuit off by its own mode is
        off as before and switches on and off as before."""
        if not self._status_off_shown() or self._view(strict=False).side == COOL_SIDE:
            return False
        shown = self._shown_mode
        return not (
            shown is not None
            and isinstance(shown.value, str)
            and _MODES.get(shown.value.strip().lower()) == HVACMode.OFF
        )

    def _hands_over(self, control_type: object) -> bool:
        """P10.5/P10.6: the circuit is controlled elsewhere."""
        if (
            isinstance(control_type, str)
            and control_type.strip().casefold() in circuit_controls.EXTERNAL_CONTROLS
        ):
            return plant_has_heat_pump(self.coordinator)
        if control_type == circuit_controls.ROOM_CONTROLLER:
            return self._zoned()
        return False

    def _zoned(self) -> bool:
        """P10.6: a listed zone belongs to the circuit, as last read; a zone
        list that is not valid keeps the last known answer."""
        readings = dict(self.coordinator.resources)
        for path, snapshot in (self.coordinator.data or {}).items():
            readings[path] = snapshot.resource
        circuits = circuit_controls.zoned_circuits(readings)
        if circuits is not None:
            self._zoned_last = self.root in circuits
        return self._zoned_last

    def _reported_guard(self, suffix: str) -> tuple[Resource, ...] | None:
        """A reading of the circuit as a guard of a write (``expected``).

        The coordinator reads it again on the gateway right before the one
        request; a change since it was shown refuses the write unsent. ``()``
        for one the circuit never reported or the active access does not
        offer (Plan 3.5), ``None`` for one without a current reading: then
        nothing is written.
        """
        path = self.root + "/" + suffix
        snapshot = (self.coordinator.data or {}).get(path)
        if snapshot is None or not offers(self.coordinator, path):
            return ()
        if (
            not self.coordinator.last_update_success
            or not snapshot.available
            or snapshot.freshness is not Freshness.FRESH
        ):
            # P16c.3: read through the local access while the cloud is down.
            local = local_control_snapshot(self.coordinator, path)
            if local is None:
                return None
            snapshot = local
        if snapshot.resource.path != path:
            return None
        return (snapshot.resource,)

    def _control_type_guard(self) -> tuple[Resource, ...] | None:
        """The circuit's control type as a guard of a write (``expected``)."""
        return self._reported_guard("controlType")

    @property
    def hvac_modes(self) -> list[HVACMode]:
        if not self.available:
            return []
        view = self._view(strict=False)
        if self._read_only_control() or self._lock_reason(view) is not None:
            current = self.hvac_mode
            return [current] if current is not None else []
        if view.side == COOL_SIDE:
            if self._mid_manual(strict=False):
                # L-11: the mode manual of a MID system, not switched here.
                return [HVACMode.COOL]
            cooling = self._cooling_mode(strict=False)
            options = (
                assess_control(cooling, context_of(self.coordinator)).options
                if cooling is not None
                else ()
            )
            return [mapped for raw, mapped in _COOL_MODES.items() if raw in options]
        mode = self._mode
        options = (
            assess_control(mode, context_of(self.coordinator)).options if mode else ()
        )
        modes = [mapped for raw, mapped in _MODES.items() if raw in options]
        if (
            mode is not None
            and HVACMode.OFF not in modes
            and (
                self._icom_off_offered(mode, strict=False)
                or self._switch_offered(mode, strict=False) is not None
                # Off for display only is listed like the off of
                # ``constants``, so the state is one of the modes; choosing
                # it is refused (``async_set_hvac_mode``).
                or self._status_off_only()
            )
        ):
            modes.insert(0, HVACMode.OFF)
        if off_blocked(self.coordinator) and self.hvac_mode != HVACMode.OFF:
            # B-044: the access lacks the guard of "off" of the heating side
            # (O and OL); an "off" the circuit is in stays listed as its
            # state, choosing it is refused (``async_set_hvac_mode``).
            modes = [item for item in modes if item != HVACMode.OFF]
        return modes

    @property
    def native_current_temperature(self) -> float | None:
        return temperature(self._resource("roomtemperature"), icom=self._icom)

    @property
    def native_target_temperature(self) -> float | None:
        if self._view(strict=False).side == COOL_SIDE:
            target = self._cooling_target(strict=False)
            if target is None or setpoint_off.declared_off(target[0]):
                return None
            return temperature(target[0])
        if self.hvac_mode == HVACMode.HEAT:
            return temperature(self._resource("manualRoomSetpoint"))
        if self.hvac_mode == HVACMode.AUTO:
            temporary = temporary_setpoint(self.coordinator, self.root, strict=False)
            if temporary is not None and temporary.shown is not None:
                # The written target, before the circuit's own target follows.
                return temporary.shown
            current = self._resource("currentRoomSetpoint")
            if current is not None and self._setpoint_off(current):
                # P10.2: the program's "off", no target.
                return None
            return temperature(current, icom=self._icom)
        return None

    def _setpoint_off(self, resource: Resource) -> bool:
        """P10.2: a setpoint reading reported as "off" (its declared off value,
        or 0 on an iCom circuit without the mode "off")."""
        mode = self._resource("operationMode")
        return setpoint_off.reported_off(resource, icom=self._icom, mode=mode)

    def _target_state(self) -> str | None:
        """P10.2/P10.3: ``off`` while the target shown is switched off."""
        if self._view(strict=False).side == COOL_SIDE:
            target = self._cooling_target(strict=False)
            return (
                setpoint_off.OFF
                if target is not None and setpoint_off.declared_off(target[0])
                else None
            )
        mode = self._shown_mode
        if mode is None:
            return None
        if self._icom_off_now(mode, strict=False):
            return setpoint_off.OFF
        current = self._resource("currentRoomSetpoint")
        if (
            self.hvac_mode == HVACMode.AUTO
            and current is not None
            and self._setpoint_off(current)
        ):
            return setpoint_off.OFF
        return None

    def _temporary_target(self, *, strict: bool = False) -> TemporarySetpoint | None:
        """The temporary setpoint as the target of the mode ``auto``; none
        while the circuit cools (P10.1, like the apps)."""
        mode = self._checked_mode(strict=strict)
        if (
            mode is None
            or mode.value != "auto"
            or self._read_only_control(strict=strict, types=_NO_TEMPORARY_CONTROL_TYPES)
            or self._season(strict=strict)[0] == COOLING_SEASON
        ):
            return None
        temporary = temporary_setpoint(self.coordinator, self.root, strict=strict)
        return temporary if temporary is not None and temporary.settable else None

    # The boost preset (P04-F1) -----------------------------------------

    def _boost(self) -> Resource | None:
        """The circuit's boost as its switch writes it: a valid reading of
        ``boostMode`` the boost switch can change (``BOOST_MODE_POLICY``,
        exactly "on" and "off" offered), reading "on" or "off"; else None."""
        from .circuit_control_writes import guards_current

        resource = self._resource(_BOOST)
        if resource is None or resource.value not in _BOOST_VALUES:
            return None
        assessment = assess_control(resource, context_of(self.coordinator))
        if (
            not assessment.eligible
            or assessment.policy is not BOOST_MODE_POLICY
            or not assessment.supports_switch
            # X72: and its guards are current, as for the boost switch.
            or not guards_current(self.coordinator, resource.path, BOOST_MODE_POLICY)
        ):
            return None
        return resource

    @property
    def preset_modes(self) -> list[str] | None:
        """P04-F1 (decision A): "boost" next to "none" while the heating side
        is shown and the boost can be changed. No "away" preset: the away
        mode is plant-wide, not a setting of the circuit."""
        if self._boost() is None or self._view(strict=False).side != HEAT_SIDE:
            return None
        return [PRESET_NONE, PRESET_BOOST]

    @property
    def preset_mode(self) -> str | None:
        boost = self._boost() if self.preset_modes else None
        if boost is None:
            return None
        return PRESET_BOOST if boost.value == "on" else PRESET_NONE

    async def async_set_preset_mode(self, preset_mode: str) -> None:
        """Switch the boost on ("boost") or off ("none"), written like the
        boost switch: its guards read again, one request, read back."""
        from .circuit_control_writes import async_set_guarded

        if (down := cloud_down_error(self.coordinator)) is not None:
            raise down
        if not self.supported_features & Feature.PRESET_MODE or preset_mode not in (
            self.preset_modes or ()
        ):
            raise self._refusal()
        await async_set_guarded(
            self.coordinator,
            self.root + "/" + _BOOST,
            "on" if preset_mode == PRESET_BOOST else "off",
            BOOST_MODE_POLICY,
        )

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        attributes: dict[str, Any] = {}
        target = self.native_target_temperature
        if not self.supported_features & Feature.TARGET_TEMPERATURE and (
            self.hvac_mode == HVACMode.AUTO or target is not None
        ):
            # HA normally publishes a target only with the writable-target
            # feature. Expose the schedule's reading, and (X73) the target of
            # a climate that is only shown (locked, read-only, a target that
            # cannot be written), without advertising a temperature command.
            attributes[ATTR_TEMPERATURE] = display_temp(
                self.hass, target, temperature_unit(self), self.precision
            )
        view = self._view(strict=False)
        temporary = temporary_setpoint(self.coordinator, self.root, strict=False)
        if self.available and temporary is not None:
            # It acts only in the mode auto of the heating side.
            attributes["temporary_override"] = (
                view.side == HEAT_SIDE
                and self.hvac_mode == HVACMode.AUTO
                and temporary.active
            )
        if self.available and (
            lock := self._lock_reason(view) or self._setpoint_lock(view)
        ):
            # Shown only: why no change (or no setpoint) is offered now.
            attributes["write_lock"] = lock
        if self.available and view.side == COOL_SIDE:
            attributes["circuit_side"] = COOL_SIDE
        elif self.available and view.season == COOLING_SEASON:
            # The heating side while the circuit cools.
            attributes["season"] = COOLING_SEASON
        if self.available and (state := self._target_state()) is not None:
            attributes["target_state"] = state
        return attributes

    @property
    def _target(self) -> Resource | None:
        return self._checked_target(strict=False)

    def _checked_target(self, *, strict: bool) -> Resource | None:
        resource = self._resource("manualRoomSetpoint", strict=strict)
        return (
            resource
            if (
                resource
                and number_policy_for_resource(resource, context_of(self.coordinator))
                and (
                    temperature(resource) is not None
                    # P10.3: switched off with 0, it takes a target again.
                    or (self._icom and self._is_icom_off_value(resource))
                )
            )
            else None
        )

    def _target_side(self) -> tuple[Resource, float, float, float] | None:
        """The writable target shown and its range and step, in its unit:
        (resource, minimum, maximum, step)."""
        if self._view(strict=False).side == COOL_SIDE:
            target = self._cooling_target(strict=False)
            if target is None:
                return None
            resource, policy = target
            if policy is None:
                return None
            assessment = assess_control(resource, context_of(self.coordinator))
            step = assessment.ui_step or policy.step
            minimum = resource.metadata.minimum
            maximum = resource.metadata.maximum
            if minimum is None or maximum is None:
                return None
            return resource, display_minimum(policy, minimum, step), maximum, step
        return None

    @property
    def supported_features(self) -> Feature:
        view = self._view(strict=False)
        if self._read_only_control() or self._lock_reason(view) is not None:
            return Feature(0)
        if view.side == COOL_SIDE:
            features = (
                Feature.TARGET_TEMPERATURE
                if self._target_side() is not None
                else Feature(0)
            )
        else:
            mode = self._mode
            raw = mode.value if mode is not None else None
            features = (
                Feature.TARGET_TEMPERATURE
                if (raw == "manual" and self._target is not None)
                or (raw == "auto" and self._temporary_target() is not None)
                else Feature(0)
            )
            if self.preset_modes:
                # P04-F1: the boost of the heating side as a preset.
                features |= Feature.PRESET_MODE
            if self._status_off_only():
                # Off for display only: no target, and no on or off.
                return features & ~Feature.TARGET_TEMPERATURE
        modes = self.hvac_modes
        if HVACMode.OFF in modes:
            features |= Feature.TURN_OFF
            if any(mode != HVACMode.OFF for mode in modes):
                # X94: on again in the mode it had (``async_turn_on``).
                features |= Feature.TURN_ON
        if self._setpoint_lock(view) is not None:
            # R-30: the modes stay; the setpoint waits for the tariff hour.
            features &= ~Feature.TARGET_TEMPERATURE
        return features

    async def async_turn_off(self) -> None:
        if self._status_off_only():
            # Off for display only: the plant's status, nothing to switch off.
            raise self._status_off_refusal()
        await self.async_set_hvac_mode(HVACMode.OFF)

    async def async_turn_on(self) -> None:
        """X94: switch a circuit that is off on again: an iCom circuit off
        with 0 or a circuit off with its summer/winter switching in its
        current mode (P10.3, P91), else in the mode its side had
        before (kept over a restart), else auto, heat or cool as offered. A
        circuit that is not off stays as it is."""
        if self.hvac_mode != HVACMode.OFF:
            return
        if self._status_off_only():
            # Off for display only: the plant's status, nothing to switch on.
            # A circuit off by its own mode switches on as before (X94).
            raise self._status_off_refusal()
        modes = [mode for mode in self.hvac_modes if mode != HVACMode.OFF]
        shown = self._shown_mode
        wanted: HVACMode | None = None
        if shown is not None and (
            self._icom_off_now(shown, strict=False)
            or self._switch_off_now(shown, strict=False) is not None
        ):
            # P10.3, P91: on again in the mode it still has.
            wanted = _MODES.get(str(shown.value))
        if wanted not in modes:
            wanted = (self._last_on or {}).get(self._view(strict=False).side)
        if wanted not in modes:
            wanted = next((mode for mode in _TURN_ON_ORDER if mode in modes), None)
        if wanted is None:
            raise self._refusal()
        await self.async_set_hvac_mode(wanted)

    @property
    def min_temp(self) -> float:
        if (side := self._target_side()) is not None:
            return TemperatureConverter.convert(
                side[1],
                TEMPERATURE_UNITS[side[0].metadata.unit or ""],
                temperature_unit(self),
            )
        if (temporary := self._temporary_target()) is not None:
            return temporary.convert(temporary.minimum, temperature_unit(self))
        resource = self._target
        if resource is None or resource.metadata.minimum is None:
            return 0
        return TemperatureConverter.convert(
            resource.metadata.minimum,
            TEMPERATURE_UNITS[resource.metadata.unit or ""],
            temperature_unit(self),
        )

    @property
    def max_temp(self) -> float:
        if (side := self._target_side()) is not None:
            return TemperatureConverter.convert(
                side[2],
                TEMPERATURE_UNITS[side[0].metadata.unit or ""],
                temperature_unit(self),
            )
        if (temporary := self._temporary_target()) is not None:
            return temporary.convert(temporary.maximum, temperature_unit(self))
        resource = self._target
        if resource is None or resource.metadata.maximum is None:
            return 0
        return TemperatureConverter.convert(
            resource.metadata.maximum,
            TEMPERATURE_UNITS[resource.metadata.unit or ""],
            temperature_unit(self),
        )

    @property
    def target_temperature_step(self) -> float | None:
        if (side := self._target_side()) is not None:
            return TemperatureDeltaConverter.convert(
                side[3],
                TEMPERATURE_UNITS[side[0].metadata.unit or ""],
                temperature_unit(self),
            )
        if (temporary := self._temporary_target()) is not None:
            return TemperatureDeltaConverter.convert(
                temporary.step, temporary.unit, temperature_unit(self)
            )
        resource = self._target
        step = (
            assess_control(resource, context_of(self.coordinator)).ui_step
            if resource
            else None
        )
        if resource is None or step is None:
            return None
        source = TEMPERATURE_UNITS[resource.metadata.unit or ""]
        return TemperatureDeltaConverter.convert(step, source, temperature_unit(self))

    def _live_capabilities(self) -> dict[str, Any]:
        attributes = dict(super()._live_capabilities() or {})
        if (step := self.target_temperature_step) is not None:
            attributes["target_temp_step"] = TemperatureDeltaConverter.convert(
                step, temperature_unit(self), self.hass.config.units.temperature_unit
            )
        return attributes

    @property
    def device_info(self) -> DeviceInfo:
        return device_info_for_resource(self.coordinator, self.root)

    # iCom: off with the setpoint 0 (P10.3) ---------------------------------

    def _is_icom_off_value(self, resource: Resource) -> bool:
        value = resource.value
        return (
            resource.has_value
            and not isinstance(value, bool)
            and isinstance(value, int | float)
            and value == setpoint_off.ICOM_OFF_VALUE
        )

    def _icom_off_now(self, mode: Resource, *, strict: bool) -> bool:
        """An iCom circuit without the mode "off" whose setpoint of the
        current mode reads 0: it is switched off."""
        if not self._icom or not setpoint_off.mode_without_off(mode):
            return False
        path = setpoint_off.setpoint_of_mode(self.root, mode.value)
        if path is None:
            return False
        resource = self._resource(path.rsplit("/", 1)[1], strict=strict)
        return resource is not None and self._is_icom_off_value(resource)

    def _icom_off_target(
        self, mode: Resource, *, strict: bool
    ) -> tuple[Resource, NumberWritePolicy] | None:
        """The setpoint that switches an iCom circuit without the mode "off"
        off in its current mode, while the gateway reports it as writable."""
        if (
            not self._icom
            or not setpoint_off.mode_without_off(mode)
            or self._read_only_control(strict=strict)
        ):
            return None
        if mode.value == "auto":
            if self._read_only_control(
                strict=strict, types=_NO_TEMPORARY_CONTROL_TYPES
            ):
                return None
            temporary = temporary_setpoint(self.coordinator, self.root, strict=strict)
            return (
                (temporary.resource, OFF_TEMPORARY_POLICY)
                if temporary is not None
                else None
            )
        if mode.value == "manual":
            target = self._resource("manualRoomSetpoint", strict=strict)
            if target is not None and number_policy_for_resource(
                target, context_of(self.coordinator)
            ):
                return target, OFF_MANUAL_POLICY
        return None

    def _icom_off_offered(self, mode: Resource, *, strict: bool) -> bool:
        return self._icom_off_target(mode, strict=strict) is not None

    # P91: off with the summer/winter switching ------------------------------

    def _switch(self, *, strict: bool) -> Resource | None:
        """The circuit's summer/winter switching as the off of its climate
        (``circuit_switch_off``): a valid reading of a known value that the
        switching select can write (``SUMMER_WINTER_MODE_POLICY``), with "off"
        and a value that switches on again advertised. None on an iCom
        gateway (off with 0, P10.3), while the plant reports the central
        season switching, and while the circuit runs on constant values or
        is run by a room controller (``ISRC``); a room controller's own
        circuits never take this policy."""
        if not self._switch_allowed(strict=strict):
            return None
        resource = self._resource(circuit_switch_off.SWITCH_LEAF, strict=strict)
        return resource if self._switch_qualifies(resource) else None

    def _switch_allowed(self, *, strict: bool) -> bool:
        """P91: whether this circuit may be switched off with its switching at
        all (the gateway, the plant and the control type)."""
        return not (
            self._icom
            or circuit_switch_off.CENTRAL_SEASON_PATH in (self.coordinator.data or {})
            or circuit_switch_off.CENTRAL_SEASON_PATH in self.coordinator.resources
            or self._read_only_control(strict=strict, types=_NO_TEMPORARY_CONTROL_TYPES)
        )

    def _switch_qualifies(self, resource: Resource | None) -> bool:
        """P91: a reading of the switching that the switching select can
        write, with "off" and a value that switches on again advertised and
        a current value among the advertised known ones: "off" or one that
        switches on again (``switches``), never cooling only."""
        if resource is None or not isinstance(resource.value, str):
            return False
        assessment = assess_control(resource, context_of(self.coordinator))
        return (
            assessment.eligible
            and assessment.policy is SUMMER_WINTER_MODE_POLICY
            and assessment.current_value_issue is None
            and resource.value in assessment.options
            # Not from cooling only: on again would change the season choice.
            and circuit_switch_off.switches(resource.value)
            and circuit_switch_off.offered(assessment.options)
        )

    def _switch_unsettled(self, mode: Resource) -> bool:
        """P91: the switching decides whether this circuit is off, but has no
        valid reading now (a write that was not confirmed, a failed reading):
        its last reading qualifies with valid flags and is still within its
        validity limit. The climate then shows no mode and changes nothing.
        A switching reported as not used, or one whose last good reading is
        past its validity limit, decides nothing: the mode is shown again."""
        if not setpoint_off.mode_without_off(mode):
            return False
        path = f"{self.root}/{circuit_switch_off.SWITCH_LEAF}"
        snapshot = (self.coordinator.data or {}).get(path)
        if snapshot is None:
            return False
        resource = snapshot.resource
        metadata = resource.metadata
        if (
            resource.path != path
            or not resource.has_value
            or resource.has_values
            or not metadata.availability_flags_valid
            or metadata.available is False
            or metadata.used is False
            or not self._switch_allowed(strict=False)
            or not self._switch_qualifies(resource)
            or self._switch(strict=False) is not None
        ):
            return False
        limit = self.coordinator.validity_limit(snapshot)
        return limit is not None and dt_util.utcnow() - snapshot.last_success <= limit

    def _switch_offered(self, mode: Resource, *, strict: bool) -> Resource | None:
        """P91: the switching that switches this circuit off, while its mode
        advertises its modes without "off"."""
        if not setpoint_off.mode_without_off(mode):
            return None
        return self._switch(strict=strict)

    def _switch_off_now(self, mode: Resource, *, strict: bool) -> Resource | None:
        """P91: the switching while it switches this circuit off (the
        setting reads "off", whatever the circuit's status says)."""
        switch = self._switch_offered(mode, strict=strict)
        if switch is None or switch.value != circuit_switch_off.SWITCH_OFF:
            return None
        return switch

    def _remember_switch(self, switch: Resource | None = None) -> None:
        """P91: keep the last value of the switching that switches the
        circuit on, to write it back after an off."""
        if switch is None:
            switch = self._switch(strict=False)
        if switch is not None and (
            value := circuit_switch_off.remembered(switch.value)
        ):
            self._last_switch = value

    @callback
    def _handle_coordinator_update(self) -> None:
        self._remember_manual()
        self._remember_on_mode()
        self._remember_switch()
        super()._handle_coordinator_update()

    def _remember_on_mode(self) -> None:
        """X94: keep the mode other than off of the side shown."""
        if not self.available:
            return
        mode = self.hvac_mode
        if mode is not None and mode != HVACMode.OFF:
            self._last_on = {
                **(self._last_on or {}),
                self._view(strict=False).side: mode,
            }

    def _remember_manual(self) -> None:
        """U-26: keep the last manual setpoint other than 0 of an iCom
        circuit, to switch it on again after an off with 0."""
        if not self._icom:
            return
        resource = self._resource("manualRoomSetpoint")
        if resource is None or temperature(resource) is None:
            return
        value = resource.value
        if isinstance(value, int | float) and not isinstance(value, bool) and value:
            self._last_manual = float(value)

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        if (extra := await self.async_get_last_extra_data()) is not None:
            stored = extra.as_dict()
            restored = stored.get(_LAST_MANUAL)
            if (
                self._last_manual is None
                and not isinstance(restored, bool)
                and isinstance(restored, int | float)
                and math.isfinite(restored)
                and restored != 0
            ):
                self._last_manual = float(restored)
            self._last_on = _restored_on_modes(stored.get(_LAST_ON)) | (
                self._last_on or {}
            )
            if self._last_switch is None:
                self._last_switch = circuit_switch_off.remembered(
                    stored.get(circuit_switch_off.STORE_KEY)
                )
        self._remember_manual()
        self._remember_on_mode()
        self._remember_switch()

    @property
    def extra_restore_state_data(self) -> ExtraStoredData | None:
        data: dict[str, Any] = {}
        if self._last_manual is not None:
            data[_LAST_MANUAL] = self._last_manual
        if self._last_on:
            data[_LAST_ON] = {side: str(mode) for side, mode in self._last_on.items()}
        if self._last_switch is not None:
            data[circuit_switch_off.STORE_KEY] = self._last_switch
        return RestoredExtraData(data) if data else None

    # Commands ---------------------------------------------------------------

    def _command_view(self) -> CircuitView:
        """The current view for a change: refused while it is locked for the
        season or its side changed since it was shown."""
        view = self._view(strict=True)
        lock = self._lock_reason(view)
        if lock == "season":
            raise _season_locked()
        if view.side != self._view(strict=False).side:
            raise _invalid()
        return view

    async def async_set_hvac_mode(self, hvac_mode: HVACMode) -> None:
        if (down := cloud_down_error(self.coordinator)) is not None:
            raise down
        view = self._command_view()
        if view.side == COOL_SIDE:
            # The cooling side's "off" needs no season guard (RV-OA-6 W2).
            await self._async_set_cooling_mode(hvac_mode, view)
            return
        if hvac_mode == HVACMode.OFF and off_blocked(self.coordinator):
            raise blocked_error()
        mode = self._checked_mode(strict=True)
        guard = self._control_type_guard()
        if (
            mode is None
            or guard is None
            or self._lock_reason(view) is not None
            or hvac_mode not in self.hvac_modes
            or self._read_only_control(strict=True)
        ):
            raise self._refusal()
        expected = (mode, *view.guards, *guard)
        if (
            hvac_mode == HVACMode.OFF
            and "off" not in assess_control(mode, context_of(self.coordinator)).options
        ):
            if self._status_off_only():
                # Off for display only: listed as the state, nothing to send.
                raise self._status_off_refusal()
            if (switch := self._switch_offered(mode, strict=True)) is not None:
                if switch.value != circuit_switch_off.SWITCH_OFF:
                    await self._async_switch_circuit_off(switch, expected)
                # Off already: nothing to send.
                return
            await self._async_switch_off(mode, expected)
            return
        if (switch := self._switch_off_now(mode, strict=True)) is not None:
            await self._async_switch_circuit_on(switch, mode, hvac_mode, expected)
            return
        if (
            self._switch_unsettled(mode)
            or self._switch_off_now(mode, strict=False) is not None
        ):
            # P91: not known whether the circuit is off, or shown as off
            # without a current reading of the switching: nothing is sent.
            raise ServiceValidationError(
                translation_domain=DOMAIN, translation_key="write_validation_failed"
            )
        if self._icom_off_now(mode, strict=True) and hvac_mode == _MODES.get(
            str(mode.value)
        ):
            await self._async_switch_on(mode, expected)
            return
        raw = next(raw for raw, mapped in _MODES.items() if mapped == hvac_mode)
        await async_set_control(
            self.coordinator,
            mode.path,
            raw,
            HEATING_CIRCUIT_OPERATION_MODE_POLICY,
            expected=expected,
        )

    async def _async_set_cooling_mode(
        self, hvac_mode: HVACMode, view: CircuitView
    ) -> None:
        """P10.1: write the cooling mode; HEAT is no mode of this side."""
        cooling = self._cooling_mode(strict=True)
        guard = self._control_type_guard()
        cooling_guard = self._cooling_guard()
        if (
            cooling is None
            or not self._cooling_mode_writable(cooling)
            or guard is None
            or cooling_guard is None
            or self._lock_reason(view) is not None
            or hvac_mode not in self.hvac_modes
            or self._read_only_control(strict=True)
        ):
            raise self._refusal()
        raw = next(raw for raw, mapped in _COOL_MODES.items() if mapped == hvac_mode)
        await async_set_control(
            self.coordinator,
            cooling.path,
            raw,
            COOLING_MODE_POLICY,
            expected=(cooling, *view.guards, *guard, *cooling_guard),
        )

    async def _async_switch_off(
        self, mode: Resource, expected: tuple[Resource, ...]
    ) -> None:
        """P10.3: switch an iCom circuit without the mode "off" off with the
        setpoint 0 of its current mode; one request, read back as exactly 0.
        Expected, untested on a real device."""
        target = self._icom_off_target(mode, strict=True)
        if target is None:
            raise _invalid()
        # U-26: keep the setpoint from before the off, to switch on again.
        self._remember_manual()
        resource, policy = target
        await async_set_control(
            self.coordinator,
            resource.path,
            setpoint_off.ICOM_OFF_VALUE,
            policy,
            expected=expected,
            fresh=(resource,),
        )

    async def _async_switch_on(
        self, mode: Resource, expected: tuple[Resource, ...]
    ) -> None:
        """P10.3: switch an iCom circuit off with 0 on again in its mode: in
        the mode auto end the temporary setpoint (-1), in the mode manual
        write the last manual setpoint other than 0 (U-26)."""
        if mode.value == "auto":
            temporary = temporary_setpoint(self.coordinator, self.root, strict=True)
            if temporary is None or not temporary.clearable:
                raise _invalid()
            await async_set_control(
                self.coordinator,
                temporary.resource.path,
                CLEAR_VALUE,
                HEATING_CIRCUIT_TEMPORARY_SETPOINT_POLICY,
                expected=(*expected, temporary.resource),
            )
            return
        target = self._checked_target(strict=True)
        last = self._last_manual
        if target is None:
            raise _invalid()
        policy = number_policy_for_resource(target, context_of(self.coordinator))
        minimum, maximum = target.metadata.minimum, target.metadata.maximum
        if (
            policy is None
            or last is None
            or (minimum is not None and last < minimum)
            or (maximum is not None and last > maximum)
        ):
            # No known setpoint, or one outside the limits reported now.
            raise ServiceValidationError(
                translation_domain=DOMAIN, translation_key="hc_climate_off_needs_target"
            )
        await async_set_control(
            self.coordinator,
            target.path,
            last,
            policy,
            expected=expected,
            fresh=(target,),
        )

    async def _async_switch_circuit_off(
        self, switch: Resource, expected: tuple[Resource, ...]
    ) -> None:
        """P91: switch the circuit off with its summer/winter switching: one
        request, read back as "off". The value before is kept to switch on
        again. A change of the switching since it was shown sends nothing."""
        self._remember_switch(switch)
        await async_set_control(
            self.coordinator,
            switch.path,
            circuit_switch_off.SWITCH_OFF,
            SUMMER_WINTER_MODE_POLICY,
            expected=(*expected, switch),
        )

    async def _async_switch_circuit_on(
        self,
        switch: Resource,
        mode: Resource,
        hvac_mode: HVACMode,
        expected: tuple[Resource, ...],
    ) -> None:
        """P91: switch a circuit off with its summer/winter switching on again
        in ``hvac_mode``. Another mode than the current one is written first,
        so the circuit stays off when that fails; then the switching takes
        its value from before the off (kept over a restart), else
        ``automatic``, else ``forced`` (``restore_value``). Each write is
        one request with a read-back; a change since it was shown sends
        nothing."""
        options = assess_control(switch, context_of(self.coordinator)).options
        value = circuit_switch_off.restore_value(self._last_switch, options)
        raw = next(raw for raw, mapped in _MODES.items() if mapped == hvac_mode)
        if value is None or raw == "off":
            raise _invalid()
        if raw != mode.value:
            await async_set_control(
                self.coordinator,
                mode.path,
                raw,
                HEATING_CIRCUIT_OPERATION_MODE_POLICY,
                expected=(*expected, switch),
            )
            # The switching is written with the readings after the mode.
            current = self._checked_mode(strict=True)
            switch_now = (
                self._switch_off_now(current, strict=True)
                if current is not None
                else None
            )
            view = self._view(strict=True)
            guard = self._control_type_guard()
            if (
                current is None
                or switch_now is None
                or guard is None
                or self._lock_reason(view) is not None
            ):
                # The new mode is confirmed, the circuit stays off; a cloud
                # that cannot be used now is named first.
                if (down := cloud_down_error(self.coordinator)) is not None:
                    raise down
                raise _invalid()
            switch, expected = switch_now, (current, *view.guards, *guard)
        await async_set_control(
            self.coordinator,
            switch.path,
            value,
            SUMMER_WINTER_MODE_POLICY,
            expected=(*expected, switch),
        )

    def _refusal(self) -> ServiceValidationError:
        """The message of a refused command of a shown circuit: its control
        is handed elsewhere (P10.5, P10.6), else the general one."""
        resource = self._resource("controlType")
        value = resource.value if resource is not None else None
        if (
            isinstance(value, str)
            and value.strip().casefold() in circuit_controls.EXTERNAL_CONTROLS
            and self._hands_over(value)
        ):
            return ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key=circuit_controls.EXTERNAL_CONTROL_REFUSAL,
            )
        if value == circuit_controls.ROOM_CONTROLLER and self._hands_over(value):
            return ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key=circuit_controls.ROOM_CONTROLLER_REFUSAL,
            )
        return _invalid()

    def _status_off_refusal(self) -> ServiceValidationError:
        """The message of a command refused while off is shown only from the
        plant's status (``_status_off_only``); a circuit controlled
        elsewhere or read only keeps its own message."""
        if self._read_only_control():
            return self._refusal()
        return ServiceValidationError(
            translation_domain=DOMAIN, translation_key="hc_climate_status_off"
        )

    async def async_set_temperature(self, **kwargs: Any) -> None:
        if (down := cloud_down_error(self.coordinator)) is not None:
            raise down
        if self._status_off_only():
            # Off for display only: no target is offered, none is taken, with
            # or without a mode sent along.
            raise self._status_off_refusal()
        value = kwargs.get(ATTR_TEMPERATURE)
        # A combined mode/temperature command must never partly change a mode;
        # X94: the current mode itself may come along (cards, bridges).
        extra = set(kwargs) - _SERVICE_KEYS
        if extra and not (
            extra == {ATTR_HVAC_MODE}
            and _same_mode(kwargs[ATTR_HVAC_MODE], self.hvac_mode)
        ):
            raise _invalid()
        view = self._command_view()
        if self._setpoint_lock(view) is not None:
            raise ServiceValidationError(
                translation_domain=DOMAIN, translation_key=TARIFF_ACTIVE_KEY
            )
        if (
            isinstance(value, bool)
            or not isinstance(value, (int, float))
            or not math.isfinite(value)
        ):
            raise _invalid()
        if view.side == COOL_SIDE:
            await self._async_set_cooling_target(float(value), view)
            return
        mode = self._checked_mode(strict=True)
        guard = self._control_type_guard()
        if (
            mode is None
            or guard is None
            or self._lock_reason(view) is not None
            or self._read_only_control(strict=True)
        ):
            raise self._refusal()
        if mode.value == "auto":
            await self._async_set_temporary(float(value), mode, (*view.guards, *guard))
            return
        target = self._checked_target(strict=True)
        if mode.value != "manual" or target is None:
            raise _invalid()
        policy = number_policy_for_resource(target, context_of(self.coordinator))
        assert policy is not None
        raw = self._native_value(value, target, policy)
        # The target is read again with the mode and the guards: its limits
        # and flags come from that reading. A new value of its own since the
        # last poll does not refuse it; the requested value replaces it.
        await async_set_control(
            self.coordinator,
            target.path,
            raw,
            policy,
            expected=(mode, *view.guards, *guard),
            fresh=(target,),
        )

    def _native_value(
        self, value: float, target: Resource, policy: NumberWritePolicy
    ) -> float:
        native_unit = TEMPERATURE_UNITS[target.metadata.unit or ""]
        raw = TemperatureConverter.convert(value, temperature_unit(self), native_unit)
        if (policy.write_grid or policy.strict_grid) and {
            temperature_unit(self),
            self.hass.config.units.temperature_unit,
        } != {native_unit}:
            # C31: a converted value, such as 70 °F, never lies exactly on the
            # gateway's grid. Use the nearest grid value instead of rejecting.
            step = assess_control(target, context_of(self.coordinator)).ui_step
            step = step or policy.step
            base = (target.metadata.minimum or 0.0) if policy.strict_grid else 0.0
            # X59: a maximum off the grid keeps a value within the limits.
            raw = snap_to_grid(
                raw,
                base,
                step,
                minimum=target.metadata.minimum,
                maximum=target.metadata.maximum,
            )
        return raw

    async def _async_set_cooling_target(self, value: float, view: CircuitView) -> None:
        """P10.1: the cooling setpoint in the mode manual with room
        temperature control, the cooling level in the mode auto while it can
        be written; nothing else (no temporary target, like the apps)."""
        cooling = self._cooling_mode(strict=True)
        guard = self._control_type_guard()
        cooling_guard = self._cooling_guard()
        if (
            cooling is None
            or guard is None
            or cooling_guard is None
            or self._lock_reason(view) is not None
            or self._read_only_control(strict=True)
        ):
            raise self._refusal()
        target = self._cooling_target(strict=True)
        resource, policy = target if target is not None else (None, None)
        if resource is None or policy is None:
            raise ServiceValidationError(
                translation_domain=DOMAIN, translation_key="hc_climate_cooling_command"
            )
        # L-11: the mode manual of a MID system is no reading to check.
        mode_guard = () if self._mid_manual(strict=True) else (cooling,)
        await async_set_control(
            self.coordinator,
            resource.path,
            self._native_value(value, resource, policy),
            policy,
            expected=(*mode_guard, *view.guards, *guard, *cooling_guard),
            fresh=(resource,),
        )

    async def _async_set_temporary(
        self, value: float, mode: Resource, guards: tuple[Resource, ...]
    ) -> None:
        """Write a target of the mode ``auto`` to the temporary setpoint.

        Never a value outside the offered range: -1 and 0 end or switch off
        a temporary setpoint and are no targets. ``guards``: the heating
        context and the control type, read again before the request.
        """
        temporary = self._temporary_target(strict=True)
        if temporary is None:
            raise _invalid()
        raw = TemperatureConverter.convert(
            value, temperature_unit(self), temporary.unit
        )
        if {
            temperature_unit(self),
            self.hass.config.units.temperature_unit,
        } != {temporary.unit}:
            # C31: a converted value never lies exactly on the grid; use the
            # nearest grid value, counted from the advertised minimum.
            raw = temporary.on_grid(raw)
        if not temporary.minimum - 1e-7 <= raw <= temporary.maximum + 1e-7:
            raise _invalid()
        await async_set_control(
            self.coordinator,
            temporary.resource.path,
            raw,
            HEATING_CIRCUIT_TEMPORARY_SETPOINT_POLICY,
            expected=(mode, *guards),
            # Read again with the mode: a temporary setpoint the gateway
            # ended at a switch point since the last poll does not refuse
            # the new one.
            fresh=(
                temporary.resource,
                *manual_floor_reading(self.coordinator, self.root),
            ),
        )


@dataclass(frozen=True, slots=True)
class TemporarySetpoint:
    """A heating circuit's writable temporary setpoint, in its own unit.

    ``minimum`` to ``maximum`` is the range a target may take: the advertised
    one, from the lowest grid value above 0. The advertised minimum may be -1
    or 0, which end or switch off a temporary setpoint; the manual setpoint's
    minimum then is the lower limit, and without one no target is offered
    (``settable``). ``clearable``: -1 can be written (``takes_clear_value``).
    """

    resource: Resource
    unit: str
    minimum: float
    maximum: float
    step: float
    settable: bool
    clearable: bool

    @property
    def value(self) -> float | None:
        value = self.resource.value
        if (
            isinstance(value, bool)
            or not isinstance(value, int | float)
            or not math.isfinite(value)
        ):
            return None
        return float(value)

    @property
    def active(self) -> bool:
        """A reading of 0 or more; a negative one (-1) means none."""
        value = self.value
        return value is not None and value >= 0

    @property
    def shown(self) -> float | None:
        """The temporary target in °C, if it lies in the offered range."""
        value = self.value
        if (
            not self.settable
            or value is None
            or not self.minimum - 1e-7 <= value <= self.maximum + 1e-7
        ):
            return None
        return TemperatureConverter.convert(value, self.unit, UnitOfTemperature.CELSIUS)

    def convert(self, value: float, unit: str) -> float:
        return TemperatureConverter.convert(value, self.unit, unit)

    def on_grid(self, value: float) -> float:
        """The nearest grid value, counted from the advertised minimum; a
        value within the offered range stays within it (X59)."""
        base = self.resource.metadata.minimum or 0.0
        return snap_to_grid(
            value, base, self.step, minimum=self.minimum, maximum=self.maximum
        )


def temporary_setpoint(
    coordinator: BoschBuderusDataUpdateCoordinator,
    root: str,
    *,
    strict: bool,
    policy: NumberWritePolicy = HEATING_CIRCUIT_TEMPORARY_SETPOINT_POLICY,
    flags: bool = True,
) -> TemporarySetpoint | None:
    """The circuit's temporary setpoint, if it can be written.

    Never on a room controller, whose zones have temporary setpoints of their
    own. ``strict`` for a change: a fresh reading of a successful cloud
    cycle, as every write needs. ``policy``: the one of a ConnectKey zone's
    side (``root``: ``/zones/zone1/heating``), whose layout is the same.
    Without ``flags`` (with ``strict``) its flags are left to the write,
    which reads it again (``fresh_resource``).
    """
    context = context_of(coordinator)
    if context.rrc_plant:
        return None
    path = f"{root}/{TEMPORARY}"
    resource = (
        fresh_resource(coordinator, path, flags=flags)
        if strict
        else valid_resource(coordinator, path)
    )
    if resource is None:
        return None
    assessment = assess_control(resource, context)
    metadata = resource.metadata
    unit = TEMPERATURE_UNITS.get(metadata.unit or "")
    step = assessment.ui_step
    advertised, maximum = metadata.minimum, metadata.maximum
    if (
        not assessment.eligible
        or assessment.policy is not policy
        or unit is None
        or advertised is None
        or maximum is None
        or step is None
        or step <= 0
    ):
        return None
    floor = (
        advertised
        if advertised > 0
        else _manual_minimum(coordinator, root, metadata.unit, strict=strict)
    )
    minimum = advertised
    if floor is not None:
        # The lowest grid value at or above the floor.
        ticks = math.ceil((floor - advertised) / step - 1e-9)
        minimum = round(advertised + ticks * step, 4)
    temporary = TemporarySetpoint(
        resource,
        unit,
        minimum,
        maximum,
        step,
        settable=floor is not None and 0 < minimum <= maximum,
        clearable=takes_clear_value(resource, step, policy),
    )
    return temporary if temporary.value is not None else None


def _manual_minimum(
    coordinator: BoschBuderusDataUpdateCoordinator,
    root: str,
    unit: str | None,
    *,
    strict: bool,
) -> float | None:
    """The positive minimum of the circuit's manual setpoint in the same unit,
    whatever its flags say (it may be reported as not used in the mode
    auto).

    ``strict`` for a change: a fresh reading of the last cloud cycle. The
    display takes the cloud reading within its validity limit, so
    the range and the target do not vanish when one cycle missed it.
    """
    path = f"{root}/manualRoomSetpoint"
    snapshot = (
        (coordinator.data or {}).get(path)
        if strict
        else coordinator.displayed_cloud_snapshot(path)
    )
    if (
        snapshot is None
        or not snapshot.available
        or snapshot.freshness is not Freshness.FRESH
    ):
        return None
    metadata = snapshot.resource.metadata
    minimum = metadata.minimum
    if (
        minimum is None
        or not math.isfinite(minimum)
        or minimum <= 0
        or canonical_unit(metadata.unit) != canonical_unit(unit)
    ):
        return None
    return minimum


def manual_floor_reading(
    coordinator: BoschBuderusDataUpdateCoordinator, root: str
) -> tuple[Resource, ...]:
    """The manual setpoint whose minimum may limit a temporary target, as
    last read: a temporary write reads it again in its request (``fresh``)
    and checks the target against its current minimum.

    Only a current reading: some gateways do not answer for the manual
    setpoint in the mode auto, and its older reading then sets no limit
    (``_manual_minimum``). Should the gateway not answer for it in the
    write's own request either, the rule does not apply.
    """
    snapshot = (coordinator.data or {}).get(f"{root}/manualRoomSetpoint")
    if (
        snapshot is None
        or not snapshot.available
        or snapshot.freshness is not Freshness.FRESH
    ):
        return ()
    return (snapshot.resource,)


def takes_clear_value(
    resource: Resource,
    step: float | None,
    policy: NumberWritePolicy = HEATING_CIRCUIT_TEMPORARY_SETPOINT_POLICY,
) -> bool:
    """Whether -1 can be written: on the grid when it lies within the
    advertised limits, or outside them all the same
    (``clear_outside_limits``)."""
    minimum, maximum = resource.metadata.minimum, resource.metadata.maximum
    if minimum is None or maximum is None or not step or step <= 0:
        return False
    if clear_outside_limits(resource, policy):
        return True
    ticks = (CLEAR_VALUE - minimum) / step
    return minimum <= CLEAR_VALUE <= maximum and math.isclose(
        ticks, round(ticks), abs_tol=1e-7
    )


def clear_outside_limits(
    resource: Resource,
    policy: NumberWritePolicy = HEATING_CIRCUIT_TEMPORARY_SETPOINT_POLICY,
) -> bool:
    """Whether the advertised limits leave the clear value -1 out."""
    return sentinel_outside_limits(resource, policy)


@dataclass(frozen=True, kw_only=True)
class TemporaryClearDescription(EntityDescription):
    """The heating circuit root is the key."""


def clear_button_descriptions(
    resources: Mapping[str, Resource], context: ControlContext
) -> tuple[TemporaryClearDescription, ...]:
    """A circuit whose writable temporary setpoint takes -1 gets a clear
    button; never on a room controller. Created disabled when the limits
    leave -1 out (written all the same; expected, untested on a real
    device)."""
    if context.rrc_plant:
        return ()
    descriptions = []
    for path, resource in resources.items():
        match = _TEMPORARY_PATH.fullmatch(path)
        if match is None or f"{match[1]}/operationMode" not in resources:
            continue
        assessment = assess_control(resource, context)
        if (
            assessment.eligible
            and assessment.policy is HEATING_CIRCUIT_TEMPORARY_SETPOINT_POLICY
            and takes_clear_value(resource, assessment.ui_step)
        ):
            descriptions.append(
                TemporaryClearDescription(
                    key=match[1],
                    entity_registry_enabled_default=not clear_outside_limits(resource),
                )
            )
    return tuple(descriptions)


def track_temporary_clear_buttons(
    entry: DiscoveryLifecycle,
    coordinator: BoschBuderusDataUpdateCoordinator,
    add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    track_control_entities(
        entry,
        coordinator,
        add_entities,
        clear_button_descriptions,
        lambda owner, description: HeatingCircuitTemporaryClearButton(
            owner,
            description.key,
            enabled_default=description.entity_registry_enabled_default,
        ),
    )


class HeatingCircuitTemporaryClearButton(
    CoordinatorEntity[BoschBuderusDataUpdateCoordinator], ButtonEntity
):
    """End the temporary setpoint of a heating circuit (write -1).

    Available in the mode ``auto`` while a temporary setpoint is active; the
    read-back must show -1 or another negative value (no setpoint active).
    Expected, untested on a real device.
    """

    _attr_has_entity_name = True
    _attr_translation_key = "heating_temporary_setpoint_clear"

    def __init__(
        self,
        coordinator: BoschBuderusDataUpdateCoordinator,
        root: str,
        *,
        enabled_default: bool = True,
    ) -> None:
        super().__init__(coordinator)
        self.root = root
        self._attr_entity_registry_enabled_default = enabled_default
        self.resource_path = f"{root}/{TEMPORARY}"
        self.extra_resource_paths = (f"{root}/operationMode",)
        key = self.resource_path.strip("/").replace("/", ":")
        self._attr_unique_id = f"{coordinator.gateway.gateway_id}:{key}:clear"
        self._attr_name = grouped_entity_name(
            coordinator,
            self.resource_path,
            localize(
                coordinator.hass.config.language,
                "Vorübergehenden Sollwert aufheben",
                "Clear temporary setpoint",
            ),
        )
        # The climate's own checks of the mode and the heating context.
        self._climate = HeatingCircuitClimate(coordinator, root)

    def _state(
        self, *, strict: bool
    ) -> tuple[Resource, Resource, tuple[Resource, ...]] | None:
        """The active temporary setpoint, the mode ``auto`` and the guards
        (heating context and, for a change, the control type), while -1 can
        be written."""
        climate = self._climate
        mode = climate._checked_mode(strict=strict)
        context = climate._checked_context(strict=strict)
        guard = climate._control_type_guard() if strict else ()
        temporary = temporary_setpoint(self.coordinator, self.root, strict=strict)
        if (
            mode is None
            or mode.value != "auto"
            or context is None
            or guard is None
            or climate._read_only_control(
                strict=strict, types=_NO_TEMPORARY_CONTROL_TYPES
            )
            or temporary is None
            or not temporary.clearable
            or not temporary.active
        ):
            return None
        return temporary.resource, mode, (*context, *guard)

    @property
    def available(self) -> bool:
        return self._state(strict=False) is not None

    async def async_press(self) -> None:
        # Like the climate: a cloud that cannot be used is named first.
        if (down := cloud_down_error(self.coordinator)) is not None:
            raise down
        state = self._state(strict=True)
        if state is None:
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                # Shown as active, but not from a current reading: no claim
                # that nothing is active.
                translation_key="write_validation_failed"
                if self._state(strict=False) is not None
                else "heating_temporary_setpoint_not_active",
            )
        resource, mode, context = state
        await async_set_control(
            self.coordinator,
            resource.path,
            CLEAR_VALUE,
            HEATING_CIRCUIT_TEMPORARY_SETPOINT_POLICY,
            expected=(mode, resource, *context),
        )

    @property
    def device_info(self) -> DeviceInfo:
        return device_info_for_resource(self.coordinator, self.root)


def valid_resource(
    coordinator: BoschBuderusDataUpdateCoordinator, path: str
) -> Resource | None:
    """O101: a reading within its validity limit, like a sensor shows it.

    The stored-inventory decision at creation and the reading checks stay
    those of ``fresh_resource``; only a failed or older cloud cycle no
    longer hides a reading that is still valid.
    """
    assumed = getattr(coordinator, "assumed_fresh", None)
    if assumed is not None and assumed(path) is not None:
        return fresh_resource(coordinator, path)
    shown = coordinator.display_snapshot(path)
    if shown is None or not shown.available or shown.freshness is not Freshness.FRESH:
        return None
    resource = shown.resource
    metadata = resource.metadata
    if (
        resource.path != path
        or not resource.has_value
        or resource.has_values
        or not metadata.availability_flags_valid
        or metadata.available is False
        or metadata.used is False
    ):
        return None
    return resource


def _invalid() -> ServiceValidationError:
    return ServiceValidationError(
        translation_domain=DOMAIN, translation_key="heating_climate_command"
    )


def _same_mode(requested: object, current: HVACMode | None) -> bool:
    """X94: whether a mode sent along with a target is the current one."""
    if current is None or not isinstance(requested, str):
        return False
    try:
        return HVACMode(requested) == current
    except ValueError:
        return False


def _season_locked() -> ServiceValidationError:
    """A change while the circuit's season is not a heating one."""
    return ServiceValidationError(
        translation_domain=DOMAIN, translation_key="heating_climate_season_locked"
    )
