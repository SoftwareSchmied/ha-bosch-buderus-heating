"""Write policies, the write context and the RRC read-back schedule.

Pure data without Home Assistant imports, so that the RRC contracts
(``rrc_contract_*``) can declare policies without importing the write
service. ``writes`` re-exports every name here.

Every field added for the RRC contracts has a default that keeps the
behaviour of the existing policies unchanged.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from datetime import timedelta
from types import MappingProxyType
from typing import Final, TypedDict

from .capabilities import APP_VIEW, ViewCapabilities
from .pointt import Resource, WriteNotConfirmed, WriteValidationError
from .pointt.models import JsonScalar

# S7: an RRC controller applies a change late. Read back after 1, 2, 4 and
# 8 seconds (15 s in all, well inside the 60 s write lock), never write twice.
RRC_READ_BACK_DELAYS: Final[tuple[float, ...]] = (1.0, 2.0, 4.0, 8.0)
# The schedule of every other gateway: 0.5, 1 and 2 seconds.
DEFAULT_READ_BACK_DELAY: Final = 0.5
DEFAULT_READ_BACK_ATTEMPTS: Final = 3
# S-08: a K30/K40 gateway may show a change only after several seconds (the
# app checks for about 10 s): read back after 0.5, 1, 2, 3 and 4 seconds
# (10.5 s in all), never write twice.
CONNECTKEY_READ_BACK_DELAYS: Final[tuple[float, ...]] = (0.5, 1.0, 2.0, 3.0, 4.0)
# P03.4: a water softener confirms a command late: read back after 2, 4 and
# 8 seconds (14 s in all), never write twice.
SOFTENER_READ_BACK_DELAYS: Final[tuple[float, ...]] = (2.0, 4.0, 8.0)


@dataclass(frozen=True, slots=True)
class WritePlan:
    """The writes of a kind of access (plan 3.10): its read-back schedule.

    The schedule of the access comes first; None leaves it to the type of
    the gateway (``coordinator.write_read_back_schedule``).
    ``above_target_delays``: the schedule while the writes of the gateway
    are above their share of the quota (None: the same schedule).
    """

    read_back_delays: tuple[float, ...] | None = None
    above_target_delays: tuple[float, ...] | None = None

    def __post_init__(self) -> None:
        for delays in (self.read_back_delays, self.above_target_delays):
            if delays is not None and (not delays or min(delays) <= 0):
                raise ValueError("a read-back schedule needs positive delays")


# The app cloud: the read-back schedule follows the type of the gateway.
APP_WRITE_PLAN: Final = WritePlan()
# Plan 3.10: the Open Web API reads a change back after 3 s and 10 s; above
# the target of the writes exactly once, after 10 s.
OPEN_WEB_API_WRITE_PLAN: Final = WritePlan(
    read_back_delays=(3.0, 7.0), above_target_delays=(10.0,)
)

# C58: how long a write waits for a running poll or write of its gateway.
# U-07: a polling cycle gives way to a waiting write between two requests,
# so a write waits for at most the one read that is running (60 s) or a
# write transaction (60 s), with some margin; still far shorter than a slow
# discovery or rescan. A write that cannot start sends nothing. The one
# value for every lock a change waits for (the coordinator's and the write
# lock of a plant, write_service.write_locked).
WRITE_LOCK_TIMEOUT: Final = timedelta(seconds=75)
# Plan 3.10 (RV-OA-6 K2): when the wait of a change for its locks ends (the
# loop time): a change that waited for the write lock of its plant waits for
# the lock of its coordinator only for the rest, never twice the limit.
_LOCK_WAIT_ENDS: Final[ContextVar[float | None]] = ContextVar(
    "write_lock_wait_ends", default=None
)


def lock_wait(limit: timedelta) -> float:
    """The seconds a change may still wait for a lock: ``limit``, or what
    is left of the one limit of the change (``lock_wait_ends``)."""
    seconds = limit.total_seconds()
    ends = _LOCK_WAIT_ENDS.get()
    if ends is None:
        return seconds
    return max(0.0, min(seconds, ends - asyncio.get_running_loop().time()))


@contextmanager
def lock_wait_ends(at: float) -> Iterator[None]:
    """Every wait for a lock within ends at the loop time ``at``."""
    token = _LOCK_WAIT_ENDS.set(at)
    try:
        yield
    finally:
        _LOCK_WAIT_ENDS.reset(token)


# A contract rule: the resource to write, the requested wire value and the
# current readings the coordinator holds (fresh snapshots and the live reads
# of ``expected``). Returns a refusal token, which is also the translation key
# of the error shown, or ``None``.
type ValueCheck = Callable[[Resource, JsonScalar, Mapping[str, Resource]], str | None]
# A read-back rule: a valid reading of the written path and the requested
# value. Returns a token (the translation key) that ends the read-back as
# not confirmed, or ``None`` to go on.
type ReadBackCheck = Callable[[Resource, JsonScalar], str | None]
# A confirmation rule: a read value and the requested wire value. True when
# the reading shows the request in effect although it is not equal to it
# (for example any negative reading after writing the clear value -1).
type ConfirmCheck = Callable[[object, JsonScalar], bool]


def _no_equivalents() -> Mapping[str, frozenset[str]]:
    return MappingProxyType({})


@dataclass(frozen=True, slots=True)
class ControlContext:
    """S11: what the coordinator knows of the plant a control belongs to.

    RRC contract variants apply only with ``rrc_plant``; the same paths exist
    on other gateways. ``None`` in place of a context means a plain one.
    """

    rrc_plant: bool = False
    # VER-03, P09.4: on an RRC plant, the heat source type reads as a heat
    # pump alone (``/heatSources/type``; a hybrid plant does not count); a
    # policy with ``heat_pump_options`` then always offers them.
    heat_pump: bool = False
    # False until a finished discovery got a definite answer for the room
    # controller evidence (``circuit_controls.room_controller_check_complete``):
    # the generic heating circuit settings wait for it, so a room controller
    # recognised late never shows them for a moment.
    room_controller_checked: bool = True
    # The gateway is an iCom gateway (``icom_profile.is_icom_gateway``: its
    # reported device type only, never a model name).
    icom: bool = False
    # An iCom system whose component list (``/system/info``) names the
    # controller HMI800 HP Light (``legacy_holidays.icom_components``).
    hmi800_hp_light: bool = False
    # The device family and the bus of the system; None until they are set
    # from the reported device type and ``/system/bus``.
    family: str | None = None
    bus: str | None = None
    # P11.9: an XCU hybrid manager on a K30/K40 whose gateway firmware is
    # older than 14.00.00 (``hybrid_gateway_update``): its strategy and
    # prices are not offered. None while that gateway firmware is not known.
    hybrid_update_required: bool | None = False
    # R8: what the plant view can do (Plan 3.5); not compared, so a context
    # equals the one of a plant shown otherwise.
    capabilities: ViewCapabilities = field(default=APP_VIEW, compare=False)


# A gateway whose room controller check is still open.
UNCHECKED_CONTEXT: Final = ControlContext(room_controller_checked=False)
GENERIC_CONTEXT: Final = ControlContext()
RRC_CONTEXT: Final = ControlContext(rrc_plant=True)
RRC_HEAT_PUMP_CONTEXT: Final = ControlContext(rrc_plant=True, heat_pump=True)


class RrcFlag(TypedDict, total=False):
    """The ``rrc_plant`` keyword of the catalog and entity builders."""

    rrc_plant: bool


def rrc_kwargs(rrc_plant: bool) -> RrcFlag:
    """``rrc_plant=True`` only for an RRC controller; other gateways call
    the builders exactly as before."""
    return {"rrc_plant": True} if rrc_plant else {}


def context_of(owner: object) -> ControlContext:
    """The write context of a coordinator; a plain one for any other owner
    (a local view, or a test double without ``control_context``)."""
    method = getattr(owner, "control_context", None)
    context = method() if callable(method) else None
    return context if isinstance(context, ControlContext) else GENERIC_CONTEXT


@dataclass(frozen=True, slots=True)
class EnumWritePolicy:
    """Identify a supported enum function and its known presentation codes."""

    path_pattern: str
    resource_types: frozenset[str]
    known_values: frozenset[str]
    known_only: bool = False
    action: bool = False
    enabled_by_default: bool = True
    # "subset": every advertised option must be known; "exact": the advertised
    # options must be exactly the known values. Anything else rejects the control.
    options_rule: str = "any"
    # The options offered only when the resource has no ``allowedValues`` key
    # at all and its current value is one of them (#113: ``userMode``).
    fallback_options: tuple[str, ...] = ()
    # Offered with ``fallback_options`` under the same condition, but only
    # while the current value is one of them (for example modes that only
    # some heat sources have); the options are then both tuples together.
    fallback_current_options: tuple[str, ...] = ()
    # Offered with ``fallback_options`` under the same condition on a plant
    # whose context reads as a heat pump (VER-03), whatever the current
    # value is.
    heat_pump_options: tuple[str, ...] = ()
    # P11.8: ``fallback_options`` without ``allowedValues`` or with an empty
    # list, whatever the current value is (a value that is none of them
    # shows as unknown).
    fallback_any_current: bool = False
    # Advertised placeholders left out of the options, such as "" (never
    # written); fewer than ``min_options`` usable options leave no control.
    ignored_options: frozenset[str] = frozenset()
    min_options: int = 1
    # A switch over two exact wire values, such as "true"/"false" (S2).
    on_value: str | None = None
    off_value: str | None = None
    # Readings that confirm a written value, such as "off" for "Off".
    equivalent_reads: Mapping[str, frozenset[str]] = field(
        default_factory=_no_equivalents, hash=False
    )
    # P03.4: a read-back schedule of its own, before the one of the context.
    read_back_delays: tuple[float, ...] | None = None
    value_check: ValueCheck | None = None
    read_back_check: ReadBackCheck | None = None
    # X109: a command that is sent on every request, also while the reading
    # already shows its value (a regeneration start of a water softener);
    # every other control sends nothing for a value it already shows.
    always_send: bool = False
    # The flags of a contract setting (``writes._contract_availability_issue``):
    # ``available`` false gives no control (an existing entity goes
    # unavailable); ``available`` true with ``used`` false keeps the control
    # and refuses every write unsent (``ControlUnused``); missing flags count
    # as true, malformed ones give no control. ``unused_writable`` keeps the
    # earlier rule for settings whose ``used`` flag the controller does not
    # tie to the control (the heating circuit): ``used`` false stays
    # writable, ``available`` false with ``used`` true is shown and locked
    # (S8, ``ControlLocked``).
    unused_writable: bool = False
    # R-01: a contract setting the controller marks as not used gets no
    # control at all (``rrc_unused``), instead of one that refuses every
    # write; missing flags count as used.
    used_required: bool = False
    # No control while the current value is not one of the offered options
    # (``current_option_not_advertised``), instead of a selection without a
    # current option.
    current_required: bool = False
    # The same flag rule for a policy outside the contracts: ``available``
    # false gives no control, ``used`` false refuses every write unsent
    # (``ControlUnused``), malformed flags give no control; missing flags
    # change nothing. Off only for controls with flag rules of their own
    # (the zones of a room controller).
    honor_flags: bool = True
    # The flags decide only about a write, on the reading it is checked
    # against (read again right before the request): ``used`` false refuses
    # it (``ControlUnused``), ``available`` false or malformed flags refuse
    # it as well. The control itself stays (the ConnectKey zones, whose
    # entities follow rules of their own).
    write_flags: bool = False
    # As ``NumberWritePolicy.create_entity``: False writes the path only
    # through an entity of its own, never as a generic selection (P14.9:
    # the currency, shown decoded, and the night tariff switch).
    create_entity: bool = True
    # S-29, R-16: a selection shows the current value as an option also
    # when it is not offered; choosing it sends nothing, and only offered
    # values are ever written.
    show_current: bool = False
    # R-15: a switch shows on only for its on value (in any letter case) and
    # off for every other reading; a write is still confirmed by its own
    # value only.
    off_reads_any: bool = False
    # Known values and fallback options read at run time instead of the two
    # fixed tuples (L-21: the IANA names, loaded once outside the event loop
    # by ``time_zone_names``); none before they are loaded.
    known_source: Callable[[], frozenset[str]] | None = field(
        default=None, compare=False, hash=False
    )
    fallback_source: Callable[[], tuple[str, ...]] | None = field(
        default=None, compare=False, hash=False
    )

    @property
    def known(self) -> frozenset[str]:
        """The known values, read at run time where a source is declared."""
        return self.known_values if self.known_source is None else self.known_source()

    @property
    def fallbacks(self) -> tuple[str, ...]:
        """The fallback options, read at run time where a source is declared."""
        if self.fallback_source is None:
            return self.fallback_options
        return self.fallback_source()

    @property
    def switch_values(self) -> tuple[str, str] | None:
        """The on and off wire values of a two-value switch, if declared."""
        if self.on_value is None or self.off_value is None:
            return None
        return self.on_value, self.off_value

    def confirms(self, read: object, requested: object) -> bool:
        """Whether a read value shows the requested one (exactly or alike)."""
        return read == requested or (
            isinstance(requested, str)
            and isinstance(read, str)
            and read in self.equivalent_reads.get(requested, frozenset())
        )


@dataclass(frozen=True, slots=True)
class NumberWritePolicy:
    """Allowlist and UI constraints for one numeric control family."""

    path_pattern: str
    unit: str
    step: float
    enabled_by_default: bool = True
    # Use the advertised step (when valid) for the UI and the value grid.
    live_step: bool = False
    # C31: the gateway rounds these Celsius setpoints to ``step``; a value off
    # that grid would be stored differently and never confirmed. Reject it.
    write_grid: bool = False
    # S2: send the value as an integer (the contract says ``int``).
    wire_integer: bool = False
    # A contract may write a path without a number entity of its own (for
    # example a climate entity's temporary setpoint).
    create_entity: bool = True
    # The unit the number entity shows instead of the resource's; "" shows
    # none. ``None`` keeps the resource's unit.
    ui_unit_override: str | None = None
    # The metadata units accepted instead of the family of ``unit`` (for
    # example {"", "other"} for a dimensionless setting).
    accepted_units: frozenset[str] | None = None
    # S-02: the reported unit is compared with ``accepted_units`` without
    # surrounding spaces and in any letter case (the list in lower case).
    units_any_case: bool = False
    # S-07: a missing or empty unit counts as °C (like the app); a reported
    # unit that is no temperature is still refused.
    missing_unit_celsius: bool = False
    # Any unit the resource reports is accepted (a price in the currency of
    # the plant); the number shows it as reported, see ``hybrid_controls``.
    free_unit: bool = False
    # Both limits must lie within (low, high), whatever the unit.
    plausible_range: tuple[float, float] | None = None
    # S-01: the limits that stand in for a limit the resource does not
    # report (premise 3: offered like the app); None requires both.
    fallback_bounds: tuple[float, float] | None = None
    # S4: values must lie on the grid of the advertised step (or ``step``
    # without one), counted from ``minValue``; others are refused, not rounded.
    strict_grid: bool = False
    # S-25: with ``strict_grid``, a value on the step counted from
    # ``maxValue`` is accepted as well (the grid of the app's picker).
    grid_from_maximum: bool = False
    value_check: ValueCheck | None = None
    read_back_check: ReadBackCheck | None = None
    # As ``EnumWritePolicy.unused_writable``.
    unused_writable: bool = False
    # As ``EnumWritePolicy.honor_flags``.
    honor_flags: bool = True
    # As ``EnumWritePolicy.write_flags``.
    write_flags: bool = False
    # A command value the gateway takes although it lies outside the
    # advertised limits (the clear value -1 of a temporary setpoint). Only
    # this exact value passes without the limit and grid checks, and only
    # while it lies outside the limits; within them the normal checks apply.
    sentinel_value: float | None = None
    # Readings that confirm a write besides the equal one.
    confirm_if: ConfirmCheck | None = None
    # After writing ``sentinel_value``: the read-back that confirms it,
    # judged on the whole reading (for example a value within its limits),
    # the reading the write started from (None for the answer of the request
    # itself) and the current readings of the write's request (X71).
    # With it the sentinel is always sent once (a current reading never
    # stands for it), and only this rule confirms it, not an equal reading.
    sentinel_confirms: (
        Callable[[Resource, Resource | None, Mapping[str, Resource]], bool] | None
    ) = None
    # The resource types the control accepts. A whole number the gateway
    # reports as ``integerValue`` needs it named (``system_controls_extra``).
    resource_types: frozenset[str] = frozenset({"floatValue"})
    # As ``EnumWritePolicy.read_back_delays``.
    read_back_delays: tuple[float, ...] | None = None
    # P10.3: an off command of the control of ``command_of`` (the policy the
    # path assesses to): it writes only this value, past the limits, the
    # grid and the floor, and only while its ``value_check`` allows it (an
    # iCom heating circuit without the mode "off" is switched off with the
    # setpoint 0). The control itself never writes it.
    off_value: float | None = None
    command_of: NumberWritePolicy | None = None


type WritePolicy = EnumWritePolicy | NumberWritePolicy


class ContractRejected(WriteValidationError):
    """A contract rule refused the value before anything was sent.

    ``reason`` is a stable token and the translation key of the error.
    """

    def __init__(self, reason: str) -> None:
        self.reason = reason
        self.translation_key = reason
        super().__init__(f"A contract rule refused the value: {reason}")


class RrcWriteNotConfirmed(WriteNotConfirmed):
    """S7: an RRC change was sent but not (yet) confirmed by a reading.

    The controller may still apply it; ``translation_key`` names the error
    shown, by default the shared "pending confirmation" text.
    """

    def __init__(
        self,
        message: str,
        *,
        reason: str = "rrc_write_pending_confirmation",
        reading: Resource | None = None,
    ) -> None:
        self.reason = reason
        self.translation_key = reason
        # ZONE-03: a valid reading that ended the wait (``read_back_check``);
        # it is current and is published as such.
        self.reading = reading
        super().__init__(message)
