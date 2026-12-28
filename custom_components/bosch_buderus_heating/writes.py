"""Validated PointT write transactions with mandatory read-back."""

from __future__ import annotations

import asyncio
import math
import re
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, replace
from functools import lru_cache
from types import MappingProxyType

from . import (
    charge_duration,
    circuit_controls,
    dhw_disinfection,
    family_controls,
    gateway_settings,
    hc_controls_extra,
    hybrid_controls,
    hybrid_settings,
    rrc,
    rrc_contract_zone,
    rrc_contracts,
    system_controls_extra,
    tank_controls,
    tbso_policy,
    variable_tariff_controls,
    zone_child_lock,
    zone_settings,
)
from .aircon_policies import AIRCON_ENUM_POLICIES, AIRCON_NUMBER_POLICIES
from .capabilities import AccessBlock
from .dhw_levels import level_setpoint
from .legacy_holidays import WDDW2_HOLIDAY_PATH
from .pointt import (
    PointTError,
    ProtocolError,
    RateLimited,
    RequestTimeout,
    Resource,
    ResourceError,
    ServiceUnavailable,
    TransportError,
    WriteError,
    WriteNotConfirmed,
    WriteRequest,
    WriteResult,
    WriteValidationError,
)
from .pointt import WriteRefused as WriteRefused
from .pointt import refusal_from as refusal_from
from .pointt.models import JsonScalar
from .resource_client import ResourceClient
from .rrc_contracts import ContractConflict
from .switch_program_selection import ACTIVE_SWITCH_PROGRAM_POLICY
from .unit_contracts import DURATION_UNITS, TEMPERATURE_UNITS, canonical_unit
from .ventilation_controls import ENUM_POLICIES as VENTILATION_ENUM_POLICIES
from .ventilation_controls import FILTER_RUN_TIME_POLICY as FILTER_RUN_TIME_POLICY
from .ventilation_controls import NUMBER_POLICIES as VENTILATION_NUMBER_POLICIES
from .ventilation_controls import (
    SUMMER_BYPASS_DURATION_POLICY,
    SUMMER_BYPASS_ENABLE_POLICY,
    ventilation_lock,
)
from .ventilation_controls import (
    VENTILATION_OPERATION_MODE_POLICY as VENTILATION_OPERATION_MODE_POLICY,
)
from .water_softener import (
    SOFTENER_PLAN_BOUNDS,
    softener_capability,
    softener_schema_issue,
    softener_unit,
)
from .write_policies import DEFAULT_READ_BACK_ATTEMPTS as DEFAULT_READ_BACK_ATTEMPTS
from .write_policies import DEFAULT_READ_BACK_DELAY as DEFAULT_READ_BACK_DELAY
from .write_policies import GENERIC_CONTEXT as GENERIC_CONTEXT
from .write_policies import RRC_CONTEXT as RRC_CONTEXT
from .write_policies import RRC_READ_BACK_DELAYS as RRC_READ_BACK_DELAYS
from .write_policies import SOFTENER_READ_BACK_DELAYS as SOFTENER_READ_BACK_DELAYS
from .write_policies import UNCHECKED_CONTEXT as UNCHECKED_CONTEXT
from .write_policies import ContractRejected as ContractRejected
from .write_policies import ControlContext as ControlContext
from .write_policies import EnumWritePolicy as EnumWritePolicy
from .write_policies import NumberWritePolicy as NumberWritePolicy
from .write_policies import RrcWriteNotConfirmed as RrcWriteNotConfirmed
from .write_policies import WritePolicy as WritePolicy
from .write_policies import context_of as context_of
from .zone_controls import (
    ZONE_MANUAL_PATTERN,
    ZONE_MODE_PATTERN,
    ZONE_MODE_SPELLINGS,
    ZONE_TEMPORARY_PATTERN,
    is_zone_control,
    zone_control_issue,
)

# C34: broad plausibility limits that only reject corrupt metadata, such as a
# placeholder maximum of 6553.5 °C. They prescribe no reference-device range.
PLAUSIBLE_TEMPERATURE_RANGE_C = (-30.0, 100.0)
PLAUSIBLE_DURATION_RANGE_MIN = (0.0, 2880.0)


class WriteBusy(WriteError):
    """C58: a poll or another write held the gateway too long; nothing was sent."""


class WriteNotSent(WriteError):
    """P16c: the write request never left: the connection could not be made,
    or the sign-in failed before it was sent. Nothing is read back; the
    other way of an iCom plant may take the change (``sign_in``: the
    sign-in failed)."""

    def __init__(self, message: str, *, sign_in: bool = False) -> None:
        super().__init__(message)
        self.sign_in = sign_in


class WriteDeferred(WriteValidationError):
    """Plan 3.10 (OA-6): the request gate of an access with a quota held a
    request of the change back: nothing was sent, nothing is repeated.
    ``reason`` is the gate's, ``until`` the wall time a cooldown or pause
    ends (None without one)."""

    def __init__(self, reason: str, until: float | None = None) -> None:
        super().__init__(f"The change was not sent ({reason})")
        self.reason = reason
        self.until = until


def _not_sent(error: BaseException) -> bool:
    """P16c: a failed write request that certainly never left."""
    from .pointt.exceptions import SignInUnavailable

    return (
        isinstance(error, SignInUnavailable)
        or getattr(error, "request_sent", None) is False
    )


class WriteDeadlineExceeded(WriteNotConfirmed):
    """D25: a write transaction ran out of its overall time and was stopped.

    Its request may already have been sent, so the change counts as not
    confirmed; a later regular reading shows what the gateway holds. Nothing
    is sent again.
    """


class ControlLocked(WriteValidationError):
    """#113: the controller shows the setting but locks it for now."""


class ControlUnused(ControlLocked):
    """The controller offers the setting but does not use it now (``used``
    false); it stays shown and is not written.

    ``contract``: a room controller's contract setting, whose message names
    the controller; any other setting gets a general one.
    """

    def __init__(self, message: str, *, contract: bool = True) -> None:
        super().__init__(message)
        self.contract = contract


# The zone controls keep entity rules of their own (``zone_control_issue``);
# their flags decide about each write, on the reading of its own request.
# S-29: read in any letter case; a current mode that is not offered is shown
# (choosing it sends nothing), only offered modes are written; without any
# list the three known modes, as for the room controller's mode.
ZONE_OPERATION_MODE_POLICY = EnumWritePolicy(
    ZONE_MODE_PATTERN,
    frozenset({"stringValue"}),
    ZONE_MODE_SPELLINGS,
    known_only=True,
    fallback_options=("off", "manual", "auto"),
    equivalent_reads=MappingProxyType(
        {
            spelling: frozenset(
                other
                for other in ZONE_MODE_SPELLINGS
                if other != spelling and other.casefold() == spelling.casefold()
            )
            for spelling in ZONE_MODE_SPELLINGS
        }
    ),
    honor_flags=False,
    write_flags=True,
    show_current=True,
)
# #113: the TC100.2 advertises no allowedValues for userMode; the controller
# has exactly the two fallback modes.
RRC_OPERATION_MODE_POLICY = EnumWritePolicy(
    rrc.MODE_PATTERN,
    frozenset({"stringValue"}),
    rrc.MODES,
    known_only=True,
    fallback_options=tuple(str(mode) for mode in rrc.FALLBACK_MODES),
    # ZONE-05: no change while the zone is unreachable or in standby.
    value_check=rrc_contract_zone.mode_value_check,
    # #113: a used but unavailable mode is shown and locked (``mode_locked``).
    honor_flags=False,
)
# With the control type rule of the circuit (``circuit_controls``).
HEATING_CIRCUIT_OPERATION_MODE_POLICY = circuit_controls.OPERATION_MODE_POLICY
# P09.8: a reading of "off" is Off and confirms it (and the other way
# round); the code written is the one the gateway advertises.
DHW_OPERATION_MODE_POLICY = EnumWritePolicy(
    r"^/dhwCircuits/[^/]+/operationMode$",
    frozenset({"stringValue"}),
    # "HCprogram": the hot water follows the heating program (KM200).
    frozenset({"Off", "low", "high", "ownprogram", "eco", "HCprogram"}),
    equivalent_reads=MappingProxyType(
        {"Off": frozenset({"off"}), "off": frozenset({"Off"})}
    ),
)
SILENT_MODE_POLICY = EnumWritePolicy(
    r"^/system/silentMode/enabled$",
    frozenset({"stringValue"}),
    frozenset({"off", "auto", "on"}),
)
SEASON_SWITCHING_POLICY = EnumWritePolicy(
    r"^/system/seasonOptimizer/mode$",
    frozenset({"stringValue"}),
    frozenset({"off", "automatic", "forcedHeat", "forcedCool"}),
)
AUXILIARY_HEATER_OPERATION_MODE_POLICY = EnumWritePolicy(
    r"^/heatSources/additionalHeater/operationMode$",
    frozenset({"stringValue"}),
    frozenset({"off", "manual", "auto"}),
)
# X109: the start is sent on every press, also while the reading still
# shows "on", and read back after 2, 4 and 8 seconds.
SOFTENER_REGENERATION_POLICY = EnumWritePolicy(
    r"^/swCircuits/[^/]+/regeneration/enabled$",
    frozenset({"stringValue"}),
    frozenset({"on"}),
    known_only=True,
    action=True,
    enabled_by_default=False,
    read_back_delays=SOFTENER_READ_BACK_DELAYS,
    always_send=True,
)
SOFTENER_HOLIDAY_POLICY = EnumWritePolicy(
    r"^/swCircuits/[^/]+/holidayMode/enabled$",
    frozenset({"stringValue"}),
    frozenset({"on", "off"}),
    known_only=True,
)
WDDW2_HOLIDAY_POLICY = EnumWritePolicy(
    r"^/system/holidayMode$",
    frozenset({"stringValue"}),
    frozenset({"on", "off"}),
    known_only=True,
)
POOL_ENABLED_POLICY = EnumWritePolicy(
    r"^/pool/enabled$",
    frozenset({"stringValue"}),
    frozenset({"on", "off"}),
    known_only=True,
    options_rule="exact",
)
# P12.7: the automatic absence (smart function) of a ConnectKey gateway:
# exactly "on"/"off" as text, enabled by default (X67); a gateway that
# reports a boolean keeps the reading only.
SMART_FUNCTION_POLICY = EnumWritePolicy(
    r"^/heatSources/smartFunction/enabled$",
    frozenset({"stringValue"}),
    frozenset({"on", "off"}),
    known_only=True,
    options_rule="exact",
    fallback_options=("on", "off"),
)
STRING_SWITCH_POLICIES = (
    WDDW2_HOLIDAY_POLICY,
    SOFTENER_HOLIDAY_POLICY,
    POOL_ENABLED_POLICY,
    SMART_FUNCTION_POLICY,
    EnumWritePolicy(
        r"^/dhwCircuits/[^/]+/charge$",
        frozenset({"stringValue"}),
        frozenset({"start", "stop"}),
    ),
    EnumWritePolicy(
        r"^/dhwCircuits/[^/]+/reduceTempOnAlarm$",
        frozenset({"stringValue"}),
        frozenset({"on", "off"}),
    ),
    EnumWritePolicy(
        r"^/system/awayMode/enabled$",
        frozenset({"stringValue"}),
        frozenset({"on", "off"}),
    ),
)
# The pool target follows the advertised limits and step of each gateway;
# without a reported step it moves in steps of 0.5 (S-46).
POOL_SETPOINT_POLICY = NumberWritePolicy(
    r"^/pool/setpointTemp$", "C", 0.5, live_step=True
)
# The value that ends a temporary setpoint of a heating circuit.
TEMPORARY_SETPOINT_CLEAR_VALUE = -1.0
# P09.1: the value that resets the current hot water setpoint to the one
# of the active level.
DHW_SETPOINT_RESET_VALUE = -1.0


def _dhw_setpoint_reset_confirmed(
    reading: Resource, before: Resource | None, related: Mapping[str, Resource]
) -> bool:
    """U-24: after writing -1, a valid reading other than -1 within the
    limits the reading reports confirms the reset; -1 itself, a value
    outside the limits or no number leaves it unconfirmed.

    X71: on a read-back (``before``: the reading the write started from) the
    value must also show the reset: it differs from the value before, or it
    equals the setpoint of the level that is active now (read in the request
    of the write, ``related``), which also confirms a reset that changed
    nothing. The old value read again alone confirms nothing.
    """
    value = reading.value
    minimum, maximum = reading.metadata.minimum, reading.metadata.maximum
    if not (
        reading.has_value
        and not isinstance(value, bool)
        and isinstance(value, int | float)
        and math.isfinite(value)
        and not _values_equal(value, DHW_SETPOINT_RESET_VALUE)
        and minimum is not None
        and maximum is not None
        and minimum <= value <= maximum
    ):
        return False
    if before is None:
        return True
    if not (before.has_value and _values_equal(value, before.value)):
        return True
    level = level_setpoint(reading.path.rsplit("/", 1)[0], related)
    return level is not None and _values_equal(value, level)


# P09.1: the current hot water setpoint, only where the gateway reports it
# as writable. Only the water heater and its reset button write it (no
# number of its own, no row in the controls dialog); -1 resets it.
# Expected, untested on a real device.
DHW_CURRENT_SETPOINT_POLICY = NumberWritePolicy(
    r"^/dhwCircuits/[^/]+/currentSetpoint$",
    "C",
    1.0,
    write_grid=True,
    create_entity=False,
    sentinel_value=DHW_SETPOINT_RESET_VALUE,
    sentinel_confirms=_dhw_setpoint_reset_confirmed,
)
# The hot water levels and the extra hot water temperature, in whole
# degrees; the water heater writes the level that is active now (P09.1).
DHW_LEVEL_POLICY = NumberWritePolicy(
    r"^/dhwCircuits/[^/]+/(?:singleChargeSetpoint|temperatureLevels/(?:eco|high|low))$",
    "C",
    1.0,
    write_grid=True,
)
# The extra hot water duration: 15-minute steps, full hours where the
# shortest duration is an hour or more or with a HMI800 HP Light (P09.2,
# ``charge_duration``).
CHARGE_DURATION_POLICY = NumberWritePolicy(
    r"^/dhwCircuits/[^/]+/chargeDuration$",
    "mins",
    15,
    value_check=charge_duration.duration_grid_check,
)


def _temporary_setpoint_cleared(read: object, requested: JsonScalar) -> bool:
    """After writing -1, any negative reading shows no temporary setpoint."""
    return (
        _values_equal(requested, TEMPORARY_SETPOINT_CLEAR_VALUE)
        and not isinstance(read, bool)
        and isinstance(read, int | float)
        and math.isfinite(read)
        and read < 0
    )


def _temporary_floor_check(
    resource: Resource, value: JsonScalar, readings: Mapping[str, Resource]
) -> str | None:
    """With an advertised minimum of 0 or below (-1 and 0 end or switch off
    a temporary setpoint), the manual setpoint's positive minimum in the same
    unit is the lowest target. The write reads the manual setpoint again in
    its request (``fresh``), so its current minimum decides."""
    minimum = resource.metadata.minimum
    if (
        minimum is None
        or minimum > 0
        or isinstance(value, bool)
        or not isinstance(value, int | float)
        or _values_equal(value, TEMPORARY_SETPOINT_CLEAR_VALUE)
    ):
        return None
    manual = readings.get(f"{resource.path.rsplit('/', 1)[0]}/manualRoomSetpoint")
    if manual is None:
        return None
    floor = manual.metadata.minimum
    # The same unit in any spelling ("C", "°C", "Celsius", K9).
    same_unit = canonical_unit(manual.metadata.unit) == canonical_unit(
        resource.metadata.unit
    )
    if floor is None or not math.isfinite(floor) or floor <= 0 or not same_unit:
        return None
    return "write_validation_failed" if value < floor - 1e-7 else None


def _whole_number_check(
    resource: Resource, value: JsonScalar, readings: Mapping[str, Resource]
) -> str | None:
    """X93: a value with a fraction is refused, not sent (a softener's salt
    alert threshold and the days until a planned regeneration)."""
    del resource, readings
    if (
        isinstance(value, bool)
        or not isinstance(value, int | float)
        or not math.isfinite(value)
        or float(value).is_integer()
    ):
        return None
    return "write_validation_failed"


# The temporary target of a heating circuit in the mode auto. Only the
# circuit's climate entity and its
# clear button write it, so it has no number of its own and no row in the
# controls dialog. A value lies within the advertised limits and on the
# advertised step (0.5 without one), counted from the minimum. The clear
# value -1 is also written when the limits leave it out; any
# negative reading confirms it. Expected,
# untested on a real device.
HEATING_CIRCUIT_TEMPORARY_SETPOINT_POLICY = NumberWritePolicy(
    r"^/heatingCircuits/[^/]+/temporaryRoomSetpoint$",
    "C",
    0.5,
    strict_grid=True,
    create_entity=False,
    sentinel_value=TEMPORARY_SETPOINT_CLEAR_VALUE,
    confirm_if=_temporary_setpoint_cleared,
    value_check=_temporary_floor_check,
)
# The temporary target of a ConnectKey zone in the mode auto, by the same
# rules: only the zone's climate entity and its clear button write it (the
# value -1 ends it). Its used and
# available flags apply. Expected, untested on a real device.
ZONE_TEMPORARY_SETPOINT_POLICY = NumberWritePolicy(
    ZONE_TEMPORARY_PATTERN,
    "C",
    0.5,
    strict_grid=True,
    create_entity=False,
    sentinel_value=TEMPORARY_SETPOINT_CLEAR_VALUE,
    confirm_if=_temporary_setpoint_cleared,
    value_check=_temporary_floor_check,
)
NUMBER_WRITE_POLICIES = (
    # ZONE-02, ZONE-05: no change while away or while the zone is locked.
    NumberWritePolicy(
        rrc.MANUAL_PATTERN,
        "C",
        0.5,
        # S-27: without reported limits those of the app (5 to 30 °C).
        fallback_bounds=rrc_contract_zone.SETPOINT_FALLBACK_BOUNDS,
        value_check=rrc_contract_zone.manual_value_check,
        honor_flags=False,
    ),
    # The advertised step, else 0.5, counted
    # from the minimum; the flags decide about each write.
    NumberWritePolicy(
        ZONE_MANUAL_PATTERN,
        "C",
        0.5,
        live_step=True,
        strict_grid=True,
        honor_flags=False,
        write_flags=True,
    ),
    ZONE_TEMPORARY_SETPOINT_POLICY,
    # X93: the salt alert threshold and the days until a planned
    # regeneration are whole numbers. S-42: a missing limit of the planned
    # regeneration counts as the app's 1 or 15 days.
    NumberWritePolicy(
        r"^/swCircuits/[^/]+/sensor/saltLevelAlarm$",
        "%",
        1.0,
        value_check=_whole_number_check,
    ),
    NumberWritePolicy(
        r"^/swCircuits/[^/]+/regeneration/singleRegAppoint$",
        "d",
        1.0,
        enabled_by_default=False,
        read_back_delays=SOFTENER_READ_BACK_DELAYS,
        value_check=_whole_number_check,
        fallback_bounds=SOFTENER_PLAN_BOUNDS,
    ),
    circuit_controls.MANUAL_SETPOINT_POLICY,
    HEATING_CIRCUIT_TEMPORARY_SETPOINT_POLICY,
    # X93: whole degrees; the gateway rounds a value between (C31).
    NumberWritePolicy(
        r"^/heatingCircuits/[^/]+/maxFlowTemp$",
        "C",
        1.0,
        enabled_by_default=False,
        write_grid=True,
    ),
    # The heating and setback levels, with the level rules of the circuit.
    circuit_controls.HEATING_LEVEL_POLICY,
    CHARGE_DURATION_POLICY,
    DHW_LEVEL_POLICY,
    DHW_CURRENT_SETPOINT_POLICY,
    POOL_SETPOINT_POLICY,
    FILTER_RUN_TIME_POLICY,
    # P22.2: how long a summer bypass release of a ventilation unit lasts.
    SUMMER_BYPASS_DURATION_POLICY,
    # R-28: the air flow of each level of a ventilation unit.
    *VENTILATION_NUMBER_POLICIES,
    # Hybrid plants: the energy prices.
    hybrid_controls.PRICE_POLICY,
    # R-03: the bivalence point of a hybrid plant.
    *hybrid_settings.NUMBER_POLICIES,
    # L-43: the fuel tank of an appliance.
    *tank_controls.NUMBER_POLICIES,
    # Heating circuit settings besides the climate entity (0.9.2).
    *circuit_controls.NUMBER_POLICIES,
    # Boost, season thresholds and further circuit settings (0.9.2).
    *hc_controls_extra.NUMBER_POLICIES,
    # Silent mode window and power, low-noise duration, pool target of the
    # heat source (0.9.2).
    *system_controls_extra.NUMBER_POLICIES,
    # The variable tariff of a K30/K40: the heating setpoints (P11.6).
    *variable_tariff_controls.NUMBER_POLICIES,
    # R-35: the switch-off time of a cloud gateway's LEDs.
    *gateway_settings.NUMBER_POLICIES,
    # Air conditioners on a PointT gateway (``/airConditioning``).
    *AIRCON_NUMBER_POLICIES,
)


@dataclass(frozen=True, slots=True)
class ControlAssessment:
    """One resource's current write contract, shared by UI and transactions."""

    policy: EnumWritePolicy | NumberWritePolicy | None
    rejection_reason: str | None
    writable: bool = False
    options: tuple[str, ...] = ()
    minimum: float | None = None
    maximum: float | None = None
    unit: str | None = None
    ui_step: float | None = None
    current_value_issue: str | None = None
    # R8: why the active access does not take a change of this readable value
    # (Plan 3.5, 3.10); never for the app cloud. It does not change which
    # policy applies or whether the control is eligible.
    blocked_by_access: AccessBlock | None = None

    @property
    def eligible(self) -> bool:
        return self.policy is not None and self.rejection_reason is None

    @property
    def platform(self) -> str | None:
        if isinstance(self.policy, NumberWritePolicy):
            return "number"
        if self.policy is None:
            return None
        if self.policy.action:
            return "button"
        return "switch" if self.supports_switch else "select"

    @property
    def supports_switch(self) -> bool:
        """Keep legacy switches only when both exact actions are advertised."""
        values = _switch_values(self.policy)
        return values is not None and values.issubset(self.options)

    @property
    def supports_select(self) -> bool:
        """Offer variants of switch functions without changing switch IDs."""
        if not isinstance(self.policy, EnumWritePolicy) or self.policy.action:
            return False
        values = _switch_values(self.policy)
        return values is None or set(self.options) != values

    @property
    def enabled_by_default(self) -> bool | None:
        if isinstance(self.policy, NumberWritePolicy):
            return self.policy.enabled_by_default
        return self.policy.enabled_by_default if self.policy is not None else None


def _switch_values(
    policy: EnumWritePolicy | NumberWritePolicy | None,
) -> frozenset[str] | None:
    """The two values of a switch policy: a legacy string switch or a
    contract switch with declared on and off values."""
    if not isinstance(policy, EnumWritePolicy):
        return None
    if policy in STRING_SWITCH_POLICIES:
        return policy.known_values
    declared = policy.switch_values
    return frozenset(declared) if declared is not None else None


def is_switch_policy(policy: object) -> bool:
    """Whether a policy writes a two-value switch."""
    return isinstance(policy, EnumWritePolicy) and _switch_values(policy) is not None


def _context(context: ControlContext | None) -> ControlContext:
    return context if context is not None else GENERIC_CONTEXT


async def _read_back_wait(seconds: float) -> None:
    """The wait before a read-back: ``asyncio.sleep`` looked up when it runs,
    not bound once at import as a default value, so a sleep put in its place
    later (a test clock) is the one that waits; the same in operation."""
    await asyncio.sleep(seconds)


# #187: reads one resource of a gateway (gateway ID, path) for a write.
type Reader = Callable[[str, str], Awaitable[Resource]]


class WriteService:
    """Validate, write once, and confirm the resulting resource value."""

    def __init__(
        self,
        client: ResourceClient,
        *,
        sleep: Callable[[float], Awaitable[None]] | None = None,
        read_back_delay: float = DEFAULT_READ_BACK_DELAY,
        read_back_attempts: int = DEFAULT_READ_BACK_ATTEMPTS,
        rrc_read_back_delays: tuple[float, ...] = RRC_READ_BACK_DELAYS,
        read_back_schedule: tuple[float, ...] | None = None,
    ) -> None:
        if read_back_delay < 0 or any(
            delay < 0 for delay in (*rrc_read_back_delays, *(read_back_schedule or ()))
        ):
            raise ValueError("Read-back delay must not be negative")
        if (
            read_back_attempts < 1
            or not rrc_read_back_delays
            or read_back_schedule == ()
        ):
            raise ValueError("Read-back attempts must be positive")
        self._client = client
        self._sleep = sleep
        self._read_back_delay = read_back_delay
        self._read_back_attempts = read_back_attempts
        self._rrc_read_back_delays = rrc_read_back_delays
        # I1: a fixed schedule for a slower gateway family (iCom).
        self._read_back_schedule = read_back_schedule

    def read_back_delays(
        self,
        context: ControlContext | None,
        policy: EnumWritePolicy | NumberWritePolicy | None = None,
    ) -> tuple[float, ...]:
        """S7: the read-back schedule of a write in this context; P03.4: the
        schedule of its policy first, if it has one."""
        if policy is not None and policy.read_back_delays:
            return policy.read_back_delays
        if _context(context).rrc_plant:
            return self._rrc_read_back_delays
        if self._read_back_schedule is not None:
            return self._read_back_schedule
        return tuple(
            self._read_back_delay * (2**attempt)
            for attempt in range(self._read_back_attempts)
        )

    async def async_write_enum(
        self,
        gateway_id: str,
        resource: Resource,
        value: str,
        policy: EnumWritePolicy,
        *,
        current: Resource | None = None,
        context: ControlContext | None = None,
        related: Mapping[str, Resource] | None = None,
        on_sent: Callable[[], None] | None = None,
        reader: Reader | None = None,
    ) -> WriteResult:
        """Write an allowlisted enum and return only a confirmed result.

        ``current`` is a reading of this resource that the caller has just
        received from the gateway (C35); it replaces a reading of our own.
        ``related`` holds the current readings a contract rule may compare
        with; ``on_sent`` is called once the write request goes out.
        ``reader`` reads the resource instead of a reading of its own path
        (#187: an air conditioner's member through its list).
        """
        read = reader or self._client.get_resource
        request = WriteRequest(gateway_id, resource.path, value)
        live = current is not None and current.path == resource.path
        if live and current is not None:
            resource = current
        elif _reads_fresh(resource.path, policy, context):
            resource = await read(gateway_id, resource.path)
        _validate_enum(resource, request, policy, context, related)
        if not policy.always_send and _enum_already_set(policy, resource, value):
            if not live:
                resource = await read(gateway_id, resource.path)
                _validate_enum(resource, request, policy, context, related)
            if _enum_already_set(policy, resource, value):
                return WriteResult(request, resource)
        return await self._async_write(
            request, resource, policy, context, on_sent, reader=reader
        )

    async def async_write_number(
        self,
        gateway_id: str,
        resource: Resource,
        value: float,
        policy: NumberWritePolicy,
        *,
        current: Resource | None = None,
        context: ControlContext | None = None,
        related: Mapping[str, Resource] | None = None,
        on_sent: Callable[[], None] | None = None,
        reader: Reader | None = None,
    ) -> WriteResult:
        """Write a bounded finite number and return only a confirmed result.

        ``current`` is a reading of this resource that the caller has just
        received from the gateway (C35); it replaces a reading of our own.
        ``related`` holds the current readings a contract rule may compare
        with; ``on_sent`` is called once the write request goes out.
        ``reader`` as in ``async_write_enum``.
        """
        read = reader or self._client.get_resource
        wire: float | int = value
        if policy.wire_integer:
            # S2: the contract says int; a fraction would be refused or cut.
            if (
                isinstance(value, bool)
                or not isinstance(value, int | float)
                or not math.isfinite(value)
                or not float(value).is_integer()
            ):
                raise WriteValidationError("Requested value must be a whole number")
            wire = int(value)
        request = WriteRequest(gateway_id, resource.path, wire)
        live = current is not None and current.path == resource.path
        if live and current is not None:
            resource = current
        elif _reads_fresh(resource.path, policy, context):
            resource = await read(gateway_id, resource.path)
        _validate_number(resource, request, policy, context, related)
        if not _confirmed_by_reading(policy, wire) and _confirms(
            policy, resource.value, wire
        ):
            if not live:
                resource = await read(gateway_id, resource.path)
                _validate_number(resource, request, policy, context, related)
            if _confirms(policy, resource.value, wire):
                return WriteResult(request, resource)
        return await self._async_write(
            request,
            resource,
            policy,
            context,
            on_sent,
            related=related,
            reader=reader,
        )

    async def _async_write(
        self,
        request: WriteRequest,
        resource: Resource,
        policy: EnumWritePolicy | NumberWritePolicy,
        context: ControlContext | None,
        on_sent: Callable[[], None] | None,
        *,
        related: Mapping[str, Resource] | None = None,
        reader: Reader | None = None,
    ) -> WriteResult:
        """A request that certainly never left ends with ``WriteNotSent``
        instead of a read-back (X72; P16c: the other way of an iCom plant may
        then take the change). A success answer without a usable value is
        read back like a timeout (X93). ``related``: the current readings a
        reading rule of the read-back may compare with (X71)."""
        value = request.value
        rrc_plant = _context(context).rrc_plant
        not_confirmed: type[WriteNotConfirmed] = (
            RrcWriteNotConfirmed if rrc_plant else WriteNotConfirmed
        )
        put_timed_out = False
        # D25: refused before sending when the transaction's time cannot
        # cover this request and its read-back.
        from .write_window import ensure_send_window

        # The local way of an iCom gateway has its own, shorter time limit.
        own = getattr(self._client, "request_seconds", None)
        ensure_send_window(
            sum(self.read_back_delays(context, policy)),
            own if isinstance(own, int | float) else None,
        )
        try:
            # X93: the answer of the request confirms nothing by itself: an
            # empty answer, one without a value or with another value (a
            # controller that applies the change late echoes the old one)
            # leaves the outcome open, and the read-back decides.
            await self._put(request, resource, on_sent)
        except RateLimited:
            raise
        except (TransportError, ResourceError) as err:
            # P03.3: a client error refused the PUT; nothing was applied, so
            # nothing is read back or sent again.
            if (refused := refusal_from(err)) is not None:
                raise refused from err
            if isinstance(err, ResourceError):  # pragma: no cover - always 4xx
                raise
            if _not_sent(err):
                from .pointt.exceptions import SignInUnavailable

                raise WriteNotSent(
                    "The write request was not sent",
                    sign_in=isinstance(err, SignInUnavailable),
                ) from err
            # A lost connection or server error may follow an applied PUT.
            # Resolve the outcome by reading, never by sending another PUT.
            put_timed_out = isinstance(err, RequestTimeout)
        except ProtocolError:
            # X93: a success answer that cannot be read leaves the outcome
            # open as well: read back, never send again.
            pass

        last_temporary_error: RequestTimeout | ServiceUnavailable | None = None
        for delay in self.read_back_delays(context, policy):
            await (_read_back_wait if self._sleep is None else self._sleep)(delay)
            try:
                confirmed = await (reader or self._client.get_resource)(
                    request.gateway_id, resource.path
                )
            except (RequestTimeout, ServiceUnavailable) as err:
                last_temporary_error = err
                continue
            except PointTError as err:
                # C32: the PUT was sent and may have taken effect. A failed
                # read-back (429, sign-in, payload, path) leaves it unconfirmed;
                # it is never reported as a refusal. The cause stays attached.
                raise not_confirmed(
                    "PointT read-back failed after the write was sent"
                ) from err
            valid = (
                confirmed.path == request.path
                and confirmed.has_value
                and (
                    not is_zone_control(request.path) or _zone_readback_valid(confirmed)
                )
                and (
                    not rrc.is_control(request.path)
                    or rrc.control_issue(confirmed) is None
                )
            )
            if valid and _read_back_confirms(
                policy, confirmed, value, resource, related
            ):
                return WriteResult(request, confirmed, put_timed_out=put_timed_out)
            if valid and policy.read_back_check is not None:
                reason = policy.read_back_check(confirmed, value)
                if reason is not None:
                    # A contract rule: this reading ends the wait (for example
                    # a temporary setpoint the controller already ended). The
                    # reading itself is valid and current.
                    raise RrcWriteNotConfirmed(
                        "PointT read-back ended the write unconfirmed",
                        reason=reason,
                        reading=confirmed,
                    )
        if last_temporary_error is not None:
            raise not_confirmed("PointT read-back could not be completed") from (
                last_temporary_error
            )
        raise not_confirmed("PointT read-back did not confirm the value")

    async def _put(
        self,
        request: WriteRequest,
        resource: Resource,
        on_sent: Callable[[], None] | None,
    ) -> None:
        """The one request of a write. ``on_sent`` is called once it went
        out, whatever its outcome (a cancellation included), but not for a
        request that certainly never left (X72)."""
        try:
            await self._client.put_resource_value(
                request.gateway_id, resource.path, request.value
            )
        except BaseException as err:
            if on_sent is not None and not _not_sent(err):
                on_sent()
            raise
        if on_sent is not None:
            on_sent()


def _reads_fresh(
    path: str,
    policy: EnumWritePolicy | NumberWritePolicy,
    context: ControlContext | None,
) -> bool:
    """S5: whether the transaction reads the resource itself before a PUT.

    A room controller's zone control always; on an RRC controller every
    contract setting, so that its flags, limits and value are checked
    against the controller's current state, not against the reading of the
    last poll. A caller may pass that current reading as ``current`` instead
    (the coordinator does; it reads a ConnectKey zone control in the request
    of its guards).
    """
    return rrc.is_control(path) or (
        _context(context).rrc_plant and rrc_contracts.owns(policy)
    )


def validate_control_value(
    resource: Resource, value: object, context: ControlContext | None = None
) -> None:
    """Validate a draft with exactly the same rules as the write transaction."""
    policy = assess_control(resource, context).policy
    if isinstance(policy, EnumWritePolicy) and isinstance(value, str):
        _validate_enum(
            resource, WriteRequest("", resource.path, value), policy, context
        )
    elif (
        isinstance(policy, NumberWritePolicy)
        and isinstance(value, (int, float))
        and not isinstance(value, bool)
    ):
        _validate_number(
            resource, WriteRequest("", resource.path, value), policy, context
        )
    else:
        raise WriteValidationError("Unsupported control value")


def _run_value_check(
    policy: EnumWritePolicy | NumberWritePolicy,
    resource: Resource,
    value: JsonScalar,
    related: Mapping[str, Resource] | None,
) -> None:
    if policy.value_check is None:
        return
    reason = policy.value_check(resource, value, related or {})
    if reason is not None:
        raise ContractRejected(reason)


def _validate_enum(
    resource: Resource,
    request: WriteRequest,
    policy: EnumWritePolicy,
    context: ControlContext | None = None,
    related: Mapping[str, Resource] | None = None,
) -> None:
    if request.path != resource.path or not re.fullmatch(
        policy.path_pattern, resource.path
    ):
        raise WriteValidationError("Resource path is not approved for this write")
    assessment = assess_control(resource, context)
    if not assessment.eligible or assessment.policy != policy:
        raise WriteValidationError("Resource does not advertise an enum write contract")
    if rrc.mode_locked(resource) or _locked(resource, policy):
        raise ControlLocked("The controller currently locks this mode")
    if _unused(resource, policy):
        raise ControlUnused(
            "The controller does not use this setting now",
            contract=rrc_contracts.owns(policy),
        )
    if _not_offered(resource, policy):
        raise WriteValidationError("The gateway does not offer this setting now")
    if not isinstance(request.value, str) or request.value not in assessment.options:
        raise WriteValidationError("Requested enum value is not currently advertised")
    _run_value_check(policy, resource, request.value, related)


def _contract_availability_issue(
    resource: Resource, policy: EnumWritePolicy | NumberWritePolicy
) -> str | None:
    """The one availability check of every contract policy (P41, S8).

    A setting the controller marks as not available gets no control at all,
    whether it is used or not (for example extra hot water on an
    instantaneous water heater, or the fireplace function while away mode
    runs); malformed flags get none either (``rrc_unavailable``). An
    available setting that is not used keeps its control, which refuses to
    write (``_unused``). A policy with ``unused_writable`` keeps the earlier
    rule: no control only when unavailable and not used, a used but
    unavailable setting is shown and locked (``_locked``). The flags come
    from ``rrc.flag_state``; readings are not affected.

    Every other policy follows the same rule unless it has flag rules of
    its own (``honor_flags``); missing flags change nothing.
    """
    if not rrc_contracts.owns(policy):
        if not policy.honor_flags:
            return None
        generic = rrc.flag_state(resource)
        if generic == "invalid":
            return "invalid_flags"
        return "not_available" if generic == "unavailable" else None
    state = rrc.flag_state(resource)
    if state == "invalid":
        return "rrc_unavailable"
    if (
        isinstance(policy, EnumWritePolicy)
        and policy.used_required
        and resource.metadata.used is False
    ):
        # R-01: not used, no control (an existing entity goes unavailable).
        return "rrc_unused"
    if policy.unused_writable:
        if state == "unavailable" and resource.metadata.used is not True:
            return "rrc_unavailable"
        return None
    return "rrc_unavailable" if state == "unavailable" else None


def _locked(resource: Resource, policy: EnumWritePolicy | NumberWritePolicy) -> bool:
    """S8: a used but unavailable contract setting with ``unused_writable``
    is shown and locked."""
    metadata = resource.metadata
    return (
        rrc_contracts.owns(policy)
        and policy.unused_writable
        and metadata.availability_flags_valid
        and metadata.used is True
        and metadata.available is False
    )


def _unused(resource: Resource, policy: EnumWritePolicy | NumberWritePolicy) -> bool:
    """An available setting the gateway does not use now: shown, never
    written (``ControlUnused``). Every contract setting and every policy
    with ``honor_flags`` or ``write_flags``."""
    return (
        (rrc_contracts.owns(policy) or policy.honor_flags or policy.write_flags)
        and not policy.unused_writable
        and rrc.flag_state(resource) == "unused"
    )


def _not_offered(
    resource: Resource, policy: EnumWritePolicy | NumberWritePolicy
) -> bool:
    """A policy with ``write_flags``: a setting the gateway does not offer
    now (``available`` false) or with malformed flags is not written."""
    return policy.write_flags and rrc.flag_state(resource) in (
        "unavailable",
        "invalid",
    )


def _validate_number(
    resource: Resource,
    request: WriteRequest,
    policy: NumberWritePolicy,
    context: ControlContext | None = None,
    related: Mapping[str, Resource] | None = None,
) -> None:
    if request.path != resource.path or not re.fullmatch(
        policy.path_pattern, resource.path
    ):
        raise WriteValidationError("Resource path is not approved for this write")
    assessment = assess_control(resource, context)
    # S-01: a missing limit counts as the policy's fallback.
    resource = with_fallback_bounds(resource, policy)
    if not assessment.eligible or assessment.policy != (policy.command_of or policy):
        raise WriteValidationError(
            "Resource does not advertise a numeric write contract"
        )
    if _locked(resource, policy):
        raise ControlLocked("The controller currently locks this setting")
    if _unused(resource, policy):
        raise ControlUnused(
            "The controller does not use this setting now",
            contract=rrc_contracts.owns(policy),
        )
    if _not_offered(resource, policy):
        raise WriteValidationError("The gateway does not offer this setting now")
    if policy.off_value is not None:
        # P10.3: an off command writes its one value, past the limits, the
        # grid and the floor, and only while its own rule allows it.
        if policy.value_check is None or not _values_equal(
            request.value, policy.off_value
        ):
            raise WriteValidationError("This command writes only its off value")
        _run_value_check(policy, resource, request.value, related)
        return
    if _sentinel_outside_limits(resource, policy, request.value):
        # The policy's command value outside the limits: no limit or grid
        # check applies to it, the contract rule still does.
        _run_value_check(policy, resource, request.value, related)
        return
    reason = _number_value_rejection_reason(resource, request.value)
    if reason is not None:
        raise WriteValidationError(f"Numeric control validation failed: {reason}")
    if is_zone_control(resource.path) and zone_control_issue(
        replace(resource, value=request.value, has_value=True)
    ):
        raise WriteValidationError("Requested value is not a valid zone temperature")
    if (
        policy.write_grid
        # Every spelling of degrees Celsius that makes the setting writable
        # (K9) keeps the grid, "Celsius" and "ºC" as much as "C".
        and canonical_unit(resource.metadata.unit) == "°C"
        and isinstance(request.value, int | float)
    ):
        grid = request.value / policy.step
        if not math.isclose(grid, round(grid), abs_tol=1e-7):
            raise WriteValidationError("Requested value is outside the step size")
    step = _live_step(resource) if policy.live_step else None
    if policy.strict_grid:
        # S4: the advertised step, else the contract's, counted from minValue.
        step = _live_step(resource) or policy.step
    minimum = resource.metadata.minimum
    if (
        step is not None
        and isinstance(request.value, int | float)
        and (minimum is not None or policy.strict_grid)
    ):
        ticks = (request.value - (minimum or 0.0)) / step
        if not math.isclose(
            ticks, round(ticks), abs_tol=1e-7
        ) and not _on_grid_from_maximum(resource, policy, request.value, step):
            raise WriteValidationError("Requested value is outside the step size")
    if rrc.is_control(resource.path):
        if rrc.control_issue(replace(resource, value=request.value, has_value=True)):
            raise WriteValidationError("Requested value is not a valid RRC temperature")
        step = resource.metadata.step_size
        if step is None and re.fullmatch(rrc.MANUAL_PATTERN, resource.path):
            # X93: the manual setpoint without an advertised step keeps the
            # grid of its policy (0.5), as the control offers it.
            step = policy.step
        minimum = resource.metadata.minimum
        if (
            step is not None
            and minimum is not None
            and isinstance(request.value, int | float)
        ):
            ticks = (request.value - minimum) / step
            if not math.isclose(ticks, round(ticks), abs_tol=1e-7):
                raise WriteValidationError(
                    "Requested RRC temperature is outside the step size"
                )
    _run_value_check(policy, resource, request.value, related)


def _on_grid_from_maximum(
    resource: Resource, policy: NumberWritePolicy, value: float, step: float
) -> bool:
    """S-25: a value on the step counted from ``maxValue``, for a policy
    that accepts that grid as well (the app counts its picker from there)."""
    maximum = resource.metadata.maximum
    if not policy.grid_from_maximum or maximum is None:
        return False
    ticks = (maximum - value) / step
    return math.isclose(ticks, round(ticks), abs_tol=1e-7)


def _sentinel_outside_limits(
    resource: Resource, policy: NumberWritePolicy, value: object
) -> bool:
    """Whether ``value`` is the policy's command value and lies outside the
    advertised limits (both limits present)."""
    sentinel = policy.sentinel_value
    minimum, maximum = resource.metadata.minimum, resource.metadata.maximum
    return (
        sentinel is not None
        and minimum is not None
        and maximum is not None
        and _values_equal(value, sentinel)
        and not minimum <= sentinel <= maximum
    )


def sentinel_outside_limits(resource: Resource, policy: NumberWritePolicy) -> bool:
    """Whether the policy's command value lies outside the resource's limits."""
    return policy.sentinel_value is not None and _sentinel_outside_limits(
        resource, policy, policy.sentinel_value
    )


def _zone_readback_valid(resource: Resource) -> bool:
    """Confirm a valid zone sample, even if its write permission was removed."""
    return zone_control_issue(resource) is None and (
        resource.path.endswith("/operationMode")
        or _number_value_rejection_reason(resource, resource.value) is None
    )


def with_fallback_bounds(resource: Resource, policy: NumberWritePolicy) -> Resource:
    """S-01: the resource with the policy's fallback for a limit it does not
    report (both, or the missing one); unchanged without a fallback or with
    both limits. S-07: a missing or empty unit counts as °C where the policy
    says so (``missing_unit_celsius``)."""
    if policy.missing_unit_celsius and not (resource.metadata.unit or "").strip():
        resource = replace(resource, metadata=replace(resource.metadata, unit="C"))
    fallback = policy.fallback_bounds
    metadata = resource.metadata
    if fallback is None or (
        metadata.minimum is not None and metadata.maximum is not None
    ):
        return resource
    return replace(
        resource,
        metadata=replace(
            metadata,
            minimum=fallback[0] if metadata.minimum is None else metadata.minimum,
            maximum=fallback[1] if metadata.maximum is None else metadata.maximum,
        ),
    )


def _number_rejection_reason(
    resource: Resource, policy: NumberWritePolicy
) -> str | None:
    """Validate the advertised numeric contract independently of the state."""
    metadata = resource.metadata
    if not metadata.writable:
        return "not_writable"
    if metadata.resource_type not in policy.resource_types:
        return "unsupported_resource_type"
    if policy.free_unit:
        pass
    elif policy.accepted_units is not None:
        unit = metadata.unit or ""
        if policy.units_any_case:
            unit = unit.strip().casefold()
        if not _unit_accepted(unit, policy.accepted_units):
            return "unsupported_unit"
    elif policy.unit in {"%", "d"}:
        supported_units = {"%"} if policy.unit == "%" else {"d", "days"}
        if softener_unit(resource) not in supported_units:
            return "unsupported_unit"
    elif policy.unit == "C":
        # Every spelling of the temperature table, Celsius and Fahrenheit
        # also in another letter case.
        if metadata.unit not in TEMPERATURE_UNITS:
            return "unsupported_unit"
    elif metadata.unit not in {
        unit for unit, native in DURATION_UNITS.items() if native != "d"
    }:
        return "unsupported_unit"
    minimum, maximum = metadata.minimum, metadata.maximum
    if minimum is None or maximum is None:
        return "missing_bounds"
    if not math.isfinite(minimum) or not math.isfinite(maximum):
        return "non_finite_bounds"
    if minimum > maximum:
        return "inverted_bounds"
    if not _plausible_bounds(minimum, maximum, metadata.unit, policy.unit):
        return "implausible_bounds"
    if policy.plausible_range is not None and not (
        policy.plausible_range[0] <= minimum and maximum <= policy.plausible_range[1]
    ):
        return "implausible_bounds"
    if (policy.live_step or policy.strict_grid) and (
        not metadata.step_size_valid
        or (metadata.step_size is not None and _live_step(resource) is None)
    ):
        return "invalid_step"
    if policy.strict_grid:
        step = _live_step(resource) or policy.step
        if maximum > minimum and step > maximum - minimum:
            # S4: a step wider than the range (``nextSetpoint`` 100) leaves
            # nothing to set; the reading itself stays shown.
            return "invalid_step"
    if softener_capability(resource.path) is not None and (
        minimum < 0 or (policy.unit == "%" and maximum > 100)
    ):
        return "invalid_softener_bounds"
    return None


def _unit_accepted(unit: str, accepted: frozenset[str]) -> bool:
    """A unit of the policy's list; a temperature in any of its spellings."""
    if unit in accepted:
        return True
    native = TEMPERATURE_UNITS.get(unit)
    return native is not None and any(
        TEMPERATURE_UNITS.get(item) == native for item in accepted
    )


def _plausible_bounds(
    minimum: float, maximum: float, unit: str | None, policy_unit: str
) -> bool:
    """C34: whether both limits lie in a broad physical range for the unit."""
    if policy_unit == "C":
        native = TEMPERATURE_UNITS.get(unit or "")
        offset, scale = {"°F": (32.0, 5 / 9), "K": (273.15, 1.0)}.get(
            native or "", (0.0, 1.0)
        )
        low, high = PLAUSIBLE_TEMPERATURE_RANGE_C
    elif policy_unit == "mins":
        offset = 0.0
        scale = {"s": 1 / 60, "h": 60.0}.get(DURATION_UNITS.get(unit or "", ""), 1.0)
        low, high = PLAUSIBLE_DURATION_RANGE_MIN
    else:
        return True
    tolerance = 1e-9
    return (minimum - offset) * scale >= low - tolerance and (
        maximum - offset
    ) * scale <= high + tolerance


def _live_step(resource: Resource) -> float | None:
    """The advertised step if it is a usable positive finite number."""
    step = resource.metadata.step_size
    if (
        isinstance(step, bool)
        or not isinstance(step, int | float)
        or not math.isfinite(step)
        or step <= 0
    ):
        return None
    return float(step)


def _number_value_rejection_reason(resource: Resource, value: object) -> str | None:
    """Validate a target against gateway bounds.

    The grid is checked in ``_validate_number``: ``write_grid``,
    ``strict_grid``/``live_step``, the step of a room controller's zone
    value and a policy's own ``value_check``; without one a step is only a UI
    hint.
    """
    if value is None:
        return "missing_value"
    if isinstance(value, bool) or not isinstance(value, int | float):
        return "invalid_value_type"
    if not math.isfinite(value):
        return "non_finite_value"
    minimum, maximum = resource.metadata.minimum, resource.metadata.maximum
    if minimum is not None and maximum is not None and not minimum <= value <= maximum:
        return "value_out_of_bounds"
    return None


# R-09: with an HMI800 HP Light the hot water mode "ownprogram" and the
# heating circuit mode "auto" are not offered (the readings stay).
_HMI800_HIDDEN = (
    (re.compile(r"/dhwCircuits/dhw[1-9][0-9]*/operationMode"), "ownprogram"),
    (re.compile(r"/heatingCircuits/hc[1-9][0-9]*/operationMode"), "auto"),
)


def advertised_options(
    resource: Resource,
    policy: EnumWritePolicy,
    context: ControlContext | None = None,
) -> tuple[JsonScalar, ...]:
    """The options offered (``_reported_options``); R-09: without the
    modes an HMI800 HP Light does not offer. A hidden mode that is the
    current reading stays, so the value stays readable (choosing it again
    changes nothing). Expected, untested: no such controller has been
    observed."""
    options = _reported_options(resource, policy, context)
    if context is None or not context.hmi800_hp_light:
        return options
    hidden = {
        value for pattern, value in _HMI800_HIDDEN if pattern.fullmatch(resource.path)
    }
    current = resource.value if resource.has_value else None
    return tuple(
        value
        for value in options
        if value not in hidden
        or (
            isinstance(current, str)
            and isinstance(value, str)
            and policy.confirms(current, value)
        )
    )


def _reported_options(
    resource: Resource,
    policy: EnumWritePolicy,
    context: ControlContext | None = None,
) -> tuple[JsonScalar, ...]:
    """The advertised values; without any ``allowedValues`` key, the policy's
    fallback options when the current value is one of them (or an equivalent
    read of one, such as "off" for "Off"), and the fallback options with
    ``fallback_current_options`` when the current value is one of those.
    With a heat pump ``context`` (VER-03) the fallback options always come
    with ``heat_pump_options``.

    An empty or different list stays as advertised, so it keeps the strict
    rules (#113, generalised from ``userMode``). A policy with
    ``fallback_any_current`` (P11.8) offers its fallback options without a
    list or with an empty one, whatever the current value is.
    """
    metadata = resource.metadata
    if policy.fallback_any_current and policy.fallbacks and not metadata.allowed_values:
        return policy.fallbacks
    if (
        policy.fallbacks
        and metadata.allowed_values_missing
        and not metadata.allowed_values
        and resource.has_value
        and isinstance(resource.value, str)
    ):
        current = resource.value
        heat_pump = (
            policy.heat_pump_options
            if context is not None and context.heat_pump
            else ()
        )
        options = tuple(dict.fromkeys((*policy.fallbacks, *heat_pump)))
        if heat_pump and any(policy.confirms(current, option) for option in options):
            return options
        if any(policy.confirms(current, option) for option in policy.fallbacks):
            return policy.fallbacks
        if any(
            policy.confirms(current, option)
            for option in policy.fallback_current_options
        ):
            return (*policy.fallbacks, *policy.fallback_current_options)
    if policy.ignored_options:
        return tuple(
            value
            for value in metadata.allowed_values
            if value not in policy.ignored_options
        )
    return metadata.allowed_values


def _enum_rejection_reason(
    resource: Resource,
    policy: EnumWritePolicy,
    context: ControlContext | None = None,
) -> str | None:
    """Accept each advertised string code without a reference-device allowlist."""
    metadata = resource.metadata
    if not metadata.writable:
        return "not_writable"
    if policy.action and (
        not resource.has_value or resource.value not in ("on", "off")
    ):
        return "unknown_action_state"
    if metadata.resource_type not in policy.resource_types:
        return "unsupported_resource_type"
    allowed = advertised_options(resource, policy, context)
    if not allowed:
        return "missing_options"
    if any(
        not isinstance(value, str) or not value or not value.isprintable()
        for value in allowed
    ):
        return "invalid_options"
    if policy.known_only and not policy.known.intersection(allowed):
        return "unsupported_options"
    advertised = set(allowed)
    if (policy.options_rule == "subset" and not advertised <= policy.known) or (
        policy.options_rule == "exact" and advertised != policy.known
    ):
        return "unsupported_options"
    usable = {
        value for value in advertised if not policy.known_only or value in policy.known
    }
    if len(usable) < policy.min_options:
        return "too_few_options"
    return None


def _enum_current_value_issue(
    resource: Resource,
    policy: EnumWritePolicy,
    context: ControlContext | None = None,
) -> str | None:
    if not resource.has_value or resource.value is None:
        return "missing_value"
    if not isinstance(resource.value, str):
        return "invalid_value_type"
    if (
        (policy.off_reads_any or policy.show_current)
        and resource.value.strip()
        and resource.value.isprintable()
    ):
        # R-15: every other reading shows off; S-29, R-16: an unknown current
        # value is shown as it is. The control stays usable either way.
        return None
    if not any(
        isinstance(option, str) and policy.confirms(resource.value, option)
        for option in advertised_options(resource, policy, context)
    ):
        return "current_option_not_advertised"
    return None


# P08.9 (U-19 q1): with an HMI800 HP Light the heating circuit's program
# selection (also the release of program B, L-12) and its temperature levels
# are not offered; hot water stays.
_HMI800_LOCKED = re.compile(
    r"/heatingCircuits/hc[1-9][0-9]*/"
    r"(?:activeSwitchProgram|switchPrograms/enableB"
    r"|temperatureLevels/(?:comfort2|eco))"
)


def profile_lock(resource: Resource, context: ControlContext | None) -> str | None:
    """A device profile that does not allow changing this control, or None.

    Returns the refusal token (also the reason shown) before any policy is
    chosen. The rules of a gateway family or controller go here and use only
    the ``context`` (for example ``hmi800_hp_light`` or ``icom``).
    """
    if (
        context is not None
        and context.hmi800_hp_light
        and _HMI800_LOCKED.fullmatch(resource.path)
    ):
        # Expected, untested: no such controller has been observed.
        return "hmi800_hp_light_profile"
    if context is not None and (
        locked := ventilation_lock(resource.path, context.family, context.bus)
    ):
        # P17.6: the ventilation of an iCom gateway or a ModBus bus.
        return locked
    return None


def assess_control(
    resource: Resource, context: ControlContext | None = None
) -> ControlAssessment:
    """Assess scalar controls without cloud requests or exposing raw values.

    S11: an RRC contract policy applies only with an RRC ``context``, and
    before the generic policies. R8: the choice does not depend on the
    access; ``blocked_by_access`` comes from the view's capabilities.
    """
    assessment = _assess_control(resource, context)
    blocked = _context(context).capabilities.blocked_by_access(resource.path)
    if blocked is None:
        return assessment
    return replace(assessment, blocked_by_access=blocked)


def _assess_control(
    resource: Resource, context: ControlContext | None
) -> ControlAssessment:
    # A known path and writable metadata do not make a compound response a
    # supported scalar. Share the read-side contract with every control caller.
    schema_issue = (
        softener_schema_issue(resource)
        if softener_capability(resource.path) is not None
        else None
    )
    if (blocked := rrc_contracts.blocked_reason(resource.path)) is not None:
        return ControlAssessment(None, blocked)
    if (locked := profile_lock(resource, context)) is not None:
        return ControlAssessment(None, locked)
    if rrc.is_control(resource.path):
        schema_issue = rrc.control_issue(resource)
    if is_zone_control(resource.path):
        schema_issue = zone_control_issue(resource)
    if resource.path == WDDW2_HOLIDAY_PATH and (
        resource.has_values
        or not resource.has_value
        or resource.value not in ("on", "off")
        or resource.metadata.unit not in (None, "")
    ):
        schema_issue = "unsupported_holiday_mode"
    try:
        policy = (
            rrc_contracts.policy_for(resource, context)
            # P17.0: the policies of a device family or bus come next.
            or family_controls.policy_for(resource, context)
            or _policy_for_path(resource.path)
        )
    except ContractConflict:
        return ControlAssessment(None, "rrc_contract_conflict")
    # L-04: a setpoint optimization over "yes"/"no" has a switch of its own.
    policy = hc_controls_extra.policy_variant(policy, resource)
    if policy in circuit_controls.GENERIC_ONLY_POLICIES:
        if _context(context).rrc_plant:
            # A room controller's circuit settings follow its contracts only.
            return ControlAssessment(None, "room_controller_contract_only")
        if not _context(context).room_controller_checked:
            # Not before the gateway is known not to be a room controller.
            return ControlAssessment(None, "room_controller_check_pending")
    if policy is not None:
        schema_issue = schema_issue or _contract_availability_issue(resource, policy)
    if isinstance(policy, EnumWritePolicy):
        current_issue = _enum_current_value_issue(resource, policy, context)
        return ControlAssessment(
            policy,
            schema_issue
            or _enum_rejection_reason(resource, policy, context)
            or (current_issue if policy.current_required else None),
            writable=resource.metadata.writable,
            options=tuple(
                dict.fromkeys(
                    value
                    for value in advertised_options(resource, policy, context)
                    if isinstance(value, str)
                    and value
                    and value.isprintable()
                    and (not policy.known_only or value in policy.known)
                )
            ),
            current_value_issue=current_issue,
        )
    if isinstance(policy, NumberWritePolicy):
        number_policy = policy
        # S-01: a missing limit counts as the policy's fallback.
        resource = with_fallback_bounds(resource, number_policy)
        if number_policy is CHARGE_DURATION_POLICY and (
            hours := _full_hour_assessment(resource, context)
        ):
            return hours
        return ControlAssessment(
            number_policy,
            schema_issue
            or _number_rejection_reason(resource, number_policy)
            or (
                _number_value_rejection_reason(resource, resource.value)
                if is_zone_control(resource.path) or rrc.is_control(resource.path)
                else None
            ),
            writable=resource.metadata.writable,
            minimum=resource.metadata.minimum,
            maximum=resource.metadata.maximum,
            unit=softener_unit(resource)
            if softener_capability(resource.path) is not None
            else resource.metadata.unit,
            ui_step=(
                resource.metadata.step_size
                if (is_zone_control(resource.path) or rrc.is_control(resource.path))
                and schema_issue is None
                and resource.metadata.step_size is not None
                else _live_step(resource)
                if (number_policy.live_step or number_policy.strict_grid)
                and _live_step(resource) is not None
                else number_policy.step
            ),
            # GA96 (Q6): a room influence of 0 is "off", a current value of
            # its own even below the reported minimum (writing keeps them).
            current_value_issue=None
            if hc_controls_extra.room_influence_off(resource)
            else _number_value_rejection_reason(
                resource, resource.value if resource.has_value else None
            ),
        )
    return ControlAssessment(None, "no_scalar_control_policy")


def _full_hour_assessment(
    resource: Resource, context: ControlContext | None
) -> ControlAssessment | None:
    """P09.2: the extra hot water duration in full hours, from the first to
    the last full hour within the limits; None where 15-minute steps stay."""
    metadata = resource.metadata
    if not charge_duration.full_hours(
        resource.path, metadata, hmi800_hp_light=_context(context).hmi800_hp_light
    ):
        return None
    bounds = charge_duration.hour_bounds(metadata)
    assert bounds is not None  # ``full_hours`` needs a full hour within
    return ControlAssessment(
        CHARGE_DURATION_POLICY,
        _contract_availability_issue(resource, CHARGE_DURATION_POLICY)
        or _number_rejection_reason(resource, CHARGE_DURATION_POLICY),
        writable=metadata.writable,
        minimum=bounds[0],
        maximum=bounds[1],
        unit=metadata.unit,
        ui_step=charge_duration.FULL_HOUR,
        current_value_issue=_number_value_rejection_reason(
            resource, resource.value if resource.has_value else None
        ),
    )


# The enum policies in the order ``assess_control`` tries them.
_ENUM_POLICIES = (
    RRC_OPERATION_MODE_POLICY,
    ZONE_OPERATION_MODE_POLICY,
    HEATING_CIRCUIT_OPERATION_MODE_POLICY,
    DHW_OPERATION_MODE_POLICY,
    SILENT_MODE_POLICY,
    SEASON_SWITCHING_POLICY,
    AUXILIARY_HEATER_OPERATION_MODE_POLICY,
    VENTILATION_OPERATION_MODE_POLICY,
    # P22.2: the summer bypass release of a ventilation unit.
    SUMMER_BYPASS_ENABLE_POLICY,
    # R-28: the demand sensitivity of a ventilation unit.
    *VENTILATION_ENUM_POLICIES,
    SOFTENER_REGENERATION_POLICY,
    # Z1: the active weekly program of a heating circuit (A/B).
    ACTIVE_SWITCH_PROGRAM_POLICY,
    # Hybrid plants: the control strategy.
    hybrid_controls.STRATEGY_POLICY,
    *STRING_SWITCH_POLICIES,
    # The summer/winter switching of a heating circuit (0.9.2).
    *circuit_controls.ENUM_POLICIES,
    # Cooling mode, boost and further switches of a heating circuit (0.9.2).
    *hc_controls_extra.ENUM_POLICIES,
    # The child lock of a zone (0.9.3).
    *zone_child_lock.ENUM_POLICIES,
    # L-20: the symbol of a zone of a ConnectKey zone controller.
    *zone_settings.ENUM_POLICIES,
    # Low-noise operation mode and the pool mode of the auxiliary heater.
    *system_controls_extra.ENUM_POLICIES,
    # L-13: the thermal disinfection mode of a hot water circuit.
    *dhw_disinfection.ENUM_POLICIES,
    # The variable tariff of a K30/K40: switches and the tariff (P11.6).
    *variable_tariff_controls.ENUM_POLICIES,
    # R-29: the SmartGrid tariff optimisation of an iCom gateway.
    *tbso_policy.ENUM_POLICIES,
    # R-04: the energy price reminder of a hybrid plant.
    *hybrid_settings.ENUM_POLICIES,
    # Air conditioners on a PointT gateway (``/airConditioning``).
    *AIRCON_ENUM_POLICIES,
)


@lru_cache(maxsize=4096)
def _policy_for_path(path: str) -> EnumWritePolicy | NumberWritePolicy | None:
    """O4: the first policy whose pattern matches, enum before number.

    The generic policies are constants, so the answer depends on the path
    alone. The RRC contract policies depend on the context and are chosen
    in ``assess_control`` before this.
    """
    for policy in _ENUM_POLICIES:
        if re.fullmatch(policy.path_pattern, path):
            return policy
    for number_policy in NUMBER_WRITE_POLICIES:
        if re.fullmatch(number_policy.path_pattern, path):
            return number_policy
    return None


def enum_policy_for_resource(
    resource: Resource, context: ControlContext | None = None
) -> EnumWritePolicy | None:
    """Return a released enum policy only when live metadata matches."""
    assessment = assess_control(resource, context)
    if assessment.eligible and isinstance(assessment.policy, EnumWritePolicy):
        return assessment.policy
    return None


def number_policy_for_resource(
    resource: Resource, context: ControlContext | None = None
) -> NumberWritePolicy | None:
    """Return a released numeric policy only when live metadata is safe."""
    assessment = assess_control(resource, context)
    if assessment.eligible and isinstance(assessment.policy, NumberWritePolicy):
        return assessment.policy
    return None


def confirms_value(
    policy: EnumWritePolicy | NumberWritePolicy | None, read: object, requested: object
) -> bool:
    """Whether a reading shows the requested value (or an equivalent read,
    or one the policy's ``confirm_if`` accepts)."""
    return (
        _values_equal(read, requested)
        or (isinstance(policy, EnumWritePolicy) and policy.confirms(read, requested))
        or (
            isinstance(policy, NumberWritePolicy)
            and policy.confirm_if is not None
            and isinstance(requested, str | int | float | bool)
            and policy.confirm_if(read, requested)
        )
    )


_confirms = confirms_value


def _enum_already_set(policy: EnumWritePolicy, resource: Resource, value: str) -> bool:
    """Whether the current reading already shows the requested code, so
    nothing is sent: the same code, or an equivalent reading that the
    gateway does not list as a code of its own (a reading of "off" for a
    listed "Off"). A code the gateway lists next to it is written as
    chosen."""
    current = resource.value
    if _values_equal(current, value):
        return True
    return (
        _confirms(policy, current, value)
        and current not in resource.metadata.allowed_values
    )


def _confirmed_by_reading(
    policy: EnumWritePolicy | NumberWritePolicy | None, requested: object
) -> bool:
    """Whether the policy's command value is confirmed by its own reading
    rule (``sentinel_confirms``) only."""
    return (
        isinstance(policy, NumberWritePolicy)
        and policy.sentinel_confirms is not None
        and policy.sentinel_value is not None
        and _values_equal(requested, policy.sentinel_value)
    )


def _read_back_confirms(
    policy: EnumWritePolicy | NumberWritePolicy,
    reading: Resource,
    requested: JsonScalar,
    before: Resource | None = None,
    related: Mapping[str, Resource] | None = None,
) -> bool:
    """Whether a read-back confirms the write (``confirms_value``, or for a
    command value with a reading rule that rule alone). ``before``: the
    reading the write started from (None for the answer of the request
    itself); ``related``: the current readings of the write's request."""
    if _confirmed_by_reading(policy, requested):
        assert isinstance(policy, NumberWritePolicy)
        assert policy.sentinel_confirms is not None
        return policy.sentinel_confirms(reading, before, related or {})
    return _confirms(policy, reading.value, requested)


def _values_equal(left: object, right: object) -> bool:
    if (
        not isinstance(left, bool)
        and not isinstance(right, bool)
        and isinstance(left, int | float)
        and isinstance(right, int | float)
    ):
        return math.isclose(float(left), float(right), abs_tol=1e-7)
    return left == right
