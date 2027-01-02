"""P17: the controls that apply only to one device family or bus.

A policy here is chosen in ``writes.assess_control`` after the RRC contracts
and before the generic policies, and only when the write context
(``ControlContext``: ``family`` from the reported device type, ``bus`` from
``/system/bus``) matches its rule. Without a family and a bus nothing here
applies, and every path keeps its generic policy (``_policy_for_path`` stays
a function of the path alone).

Pure data without Home Assistant imports, like ``write_policies``.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from functools import lru_cache
from typing import Final

from . import legacy_bus_controls as legacy
from .aircon_policies import AIRCON_PV_POLICY
from .pointt import Resource
from .wddw2_controls import (
    WDDW2_APPLIANCE_POWER_POLICY,
    WDDW2_BOOST_POLICY,
    WDDW2_MANUAL_SETPOINT_POLICY,
    WDDW2_OPERATION_MODE_POLICY,
    WDDW2_RECIRCULATION_POLICY,
    WDDW2_RECIRCULATION_START_POLICY,
    WDDW2_SAFETY_TEMPERATURE_POLICY,
    WDDW2_SYSTEM_OF_UNITS_POLICY,
    boost_offered,
    recirculation_start,
    recirculation_switch,
)
from .write_policies import ControlContext, EnumWritePolicy, NumberWritePolicy

type FamilyPolicy = EnumWritePolicy | NumberWritePolicy

FAMILY_ICOM: Final = "icom"
FAMILY_RAC: Final = "rac"
FAMILY_WDDW2: Final = "wddw2"


@dataclass(frozen=True, slots=True)
class FamilyRule:
    """A policy and the families (and buses) it applies to.

    ``buses`` None: any bus of these families. ``when``: a further condition
    on the reading (for example the values it lists).
    """

    policy: FamilyPolicy
    families: frozenset[str]
    buses: frozenset[str] | None = None
    when: Callable[[Resource], bool] | None = None

    def applies(self, family: str | None, bus: str | None) -> bool:
        return family in self.families and (self.buses is None or bus in self.buses)


@dataclass(frozen=True, slots=True)
class EntitySpec:
    """How a family policy appears as an entity."""

    key: str
    icon: str | None = None
    # A configuration entity (kept out of scenes and area calls).
    config: bool = False


# P17.5 (L-69, R-14): the pool heating of an iCom gateway, written as the
# text "on" or "off" on /heatSources/poolStatus. Only where the gateway allows
# writing and lists exactly these two values, or (S-46, premise 3) lists no
# values at all while the current value is "on" or "off"; enabled by default
# (X67). A list the gateway reports keeps its strict rule. Expected, untested
# on a real installation.
ICOM_POOL_STATUS_POLICY: Final = EnumWritePolicy(
    r"^/heatSources/poolStatus$",
    frozenset({"stringValue"}),
    frozenset({"on", "off"}),
    known_only=True,
    options_rule="exact",
    fallback_options=("on", "off"),
    on_value="on",
    off_value="off",
)

_ICOM: Final = frozenset({FAMILY_ICOM})
_WDDW2: Final = frozenset({FAMILY_WDDW2})
_EMS1: Final = frozenset({"EMS1_0"})
_CAN: Final = frozenset({"CAN"})

# The rules in the order they are tried.
RULES: Final[tuple[FamilyRule, ...]] = (
    FamilyRule(ICOM_POOL_STATUS_POLICY, _ICOM),
    # P17.7: the solar operation of an air conditioner (its own entities).
    FamilyRule(AIRCON_PV_POLICY, frozenset({FAMILY_RAC})),
    # P17.3: a WDDW2 electric water heater.
    FamilyRule(WDDW2_OPERATION_MODE_POLICY, _WDDW2),
    FamilyRule(WDDW2_MANUAL_SETPOINT_POLICY, _WDDW2),
    FamilyRule(WDDW2_BOOST_POLICY, _WDDW2, when=boost_offered),
    FamilyRule(WDDW2_APPLIANCE_POWER_POLICY, _WDDW2),
    FamilyRule(WDDW2_RECIRCULATION_POLICY, _WDDW2, when=recirculation_switch),
    FamilyRule(WDDW2_RECIRCULATION_START_POLICY, _WDDW2, when=recirculation_start),
    FamilyRule(WDDW2_SAFETY_TEMPERATURE_POLICY, _WDDW2),
    FamilyRule(WDDW2_SYSTEM_OF_UNITS_POLICY, _WDDW2),
    # P17.2: an iCom system on an EMS1 or CAN bus.
    FamilyRule(legacy.EMS1_HC_MODE_POLICY, _ICOM, _EMS1),
    FamilyRule(legacy.CAN_HC_MODE_POLICY, _ICOM, _CAN),
    FamilyRule(legacy.EMS1_DHW_MODE_POLICY, _ICOM, _EMS1),
    FamilyRule(legacy.CAN_DHW_MODE_POLICY, _ICOM, _CAN),
    FamilyRule(legacy.CAN_ACTIVATED_LEVEL_POLICY, _ICOM, _CAN),
    FamilyRule(legacy.CAN_ACTIVE_DHW_PROGRAM_POLICY, _ICOM, _CAN),
    *(
        FamilyRule(legacy.HC_LEVEL_POLICIES[level], _ICOM, _EMS1)
        for level in legacy.EMS1_HC_LEVELS
    ),
    *(
        FamilyRule(legacy.HC_LEVEL_POLICIES[level], _ICOM, _CAN)
        for level in legacy.CAN_HC_LEVELS
    ),
    *(
        FamilyRule(policy, _ICOM, _EMS1)
        for policy in legacy.EMS1_DHW_LEVEL_POLICIES.values()
    ),
    FamilyRule(legacy.CAN_DHW_LEVEL_POLICY, _ICOM, _CAN),
    FamilyRule(legacy.CAN_EXTRA_DHW_POLICY, _ICOM, _CAN),
)

# The entities of the family policies, by platform.
_SWITCHES: Final[tuple[tuple[FamilyPolicy, EntitySpec], ...]] = (
    (ICOM_POOL_STATUS_POLICY, EntitySpec("icom_pool_status", "mdi:pool")),
    (WDDW2_APPLIANCE_POWER_POLICY, EntitySpec("wddw2_appliance_power", config=True)),
    (WDDW2_RECIRCULATION_POLICY, EntitySpec("wddw2_recirculation")),
    (
        WDDW2_SAFETY_TEMPERATURE_POLICY,
        EntitySpec("wddw2_safety_temperature", config=True),
    ),
)
_SELECTS: Final[tuple[tuple[FamilyPolicy, EntitySpec], ...]] = (
    (legacy.EMS1_HC_MODE_POLICY, EntitySpec("legacy_bus_hc_operation_mode")),
    (legacy.CAN_HC_MODE_POLICY, EntitySpec("legacy_bus_hc_operation_mode")),
    (legacy.EMS1_DHW_MODE_POLICY, EntitySpec("legacy_bus_dhw_operation_mode")),
    (legacy.CAN_DHW_MODE_POLICY, EntitySpec("legacy_bus_dhw_operation_mode")),
    (legacy.CAN_ACTIVATED_LEVEL_POLICY, EntitySpec("legacy_bus_activated_level")),
    (
        legacy.CAN_ACTIVE_DHW_PROGRAM_POLICY,
        EntitySpec("legacy_bus_active_dhw_program"),
    ),
    (WDDW2_OPERATION_MODE_POLICY, EntitySpec("wddw2_operation_mode")),
    (WDDW2_BOOST_POLICY, EntitySpec("wddw2_boost")),
    (WDDW2_SYSTEM_OF_UNITS_POLICY, EntitySpec("wddw2_system_of_units", config=True)),
)
_NUMBERS: Final[tuple[tuple[FamilyPolicy, EntitySpec], ...]] = (
    (WDDW2_MANUAL_SETPOINT_POLICY, EntitySpec("wddw2_manual_setpoint")),
    *(
        (policy, EntitySpec(f"legacy_bus_level_{level}"))
        for level, policy in legacy.HC_LEVEL_POLICIES.items()
    ),
    (legacy.CAN_DHW_LEVEL_POLICY, EntitySpec("legacy_bus_dhw_level")),
    *(
        (policy, EntitySpec(f"legacy_bus_dhw_level_{level}"))
        for level, policy in legacy.EMS1_DHW_LEVEL_POLICIES.items()
    ),
    (
        legacy.CAN_EXTRA_DHW_POLICY,
        EntitySpec("legacy_bus_extra_dhw_hours", "mdi:timer-outline"),
    ),
)


def policy_for(
    resource: Resource, context: ControlContext | None
) -> FamilyPolicy | None:
    """The family policy of a reading in this context, or None."""
    if context is None or (context.family is None and context.bus is None):
        return None
    # The first rule of the path whose condition the reading meets (S-16:
    # the recirculation switch or its start button).
    return next(
        (
            rule.policy
            for rule in _rules_for(resource.path, context.family, context.bus)
            if rule.when is None or rule.when(resource)
        ),
        None,
    )


@lru_cache(maxsize=4096)
def _rules_for(
    path: str, family: str | None, bus: str | None
) -> tuple[FamilyRule, ...]:
    return tuple(
        rule
        for rule in RULES
        if rule.applies(family, bus) and re.fullmatch(rule.policy.path_pattern, path)
    )


# I194: the policies of the levels of the permanent modes of an EMS1 circuit.
_PERMANENT_LEVEL_POLICIES: Final = tuple(
    legacy.HC_LEVEL_POLICIES[level] for level in legacy.PERMANENT_HC_LEVELS
)


def enabled_by_default(
    policy: EnumWritePolicy | NumberWritePolicy, path: str, paths: Iterable[str]
) -> bool:
    """Whether the entity of a control is enabled by default.

    The policy's own default, except for the levels of the permanent modes
    of an EMS1 circuit (I194): those follow the levels of their own circuit
    among `paths` (``legacy_bus_controls.permanent_levels_enabled``; the
    paths from ``legacy_bus_controls.reported_levels``).
    """
    if follows_levels(policy):
        return legacy.permanent_levels_enabled(path, paths)
    return policy.enabled_by_default


def follows_levels(policy: object) -> bool:
    """I194: whether the default of a policy follows the levels of its
    circuit (``enabled_by_default`` with ``legacy.reported_levels``)."""
    return any(policy is known for known in _PERMANENT_LEVEL_POLICIES)


def owns(policy: object) -> bool:
    """Whether a policy is one of the family policies."""
    return any(rule.policy is policy for rule in RULES)


def _spec(
    table: tuple[tuple[FamilyPolicy, EntitySpec], ...], policy: object
) -> EntitySpec | None:
    return next((spec for known, spec in table if known is policy), None)


def switch_spec(policy: object) -> EntitySpec | None:
    """The switch of a family policy, or None."""
    return _spec(_SWITCHES, policy)


def select_spec(policy: object) -> EntitySpec | None:
    """The selection of a family policy, or None."""
    return _spec(_SELECTS, policy)


def number_spec(policy: object) -> EntitySpec | None:
    """The number of a family policy, or None."""
    return _spec(_NUMBERS, policy)
