"""The guarded writes of the heating circuit settings (``circuit_controls``)
and of the ConnectKey zones' older number and select entities.

The number and select entities and the controls dialog write these settings
through the coordinator as every other control (one request, read-back, no
second request). Before the request the coordinator reads the guards again
on the gateway, in one request with the setting itself: a change of a guard
since it was shown sends nothing, and the setting's own limits and flags
come from that reading. A guard the plant has but without a current reading
sends nothing either. An entity sets a value of its own, so a change
of the setting's value since the last poll does not refuse it; the controls
dialog compares it with the value it showed. A zone's guards are the season
and control type of its heating circuit, as on the zone's climate entity.
"""

from __future__ import annotations

from homeassistant.exceptions import ServiceValidationError

from . import circuit_controls, hc_controls_extra, hybrid_controls, variable_tariff
from .capabilities import offers
from .circuit_controls import (
    CONSTANT_CONTROL,
    CONSTANT_CONTROL_REFUSAL,
    CONTROL_TYPE,
)
from .const import DOMAIN
from .control import async_set_control, cloud_down_error
from .coordinator import BoschBuderusDataUpdateCoordinator, Freshness
from .family_controls import policy_for
from .icom_profile import is_icom_gateway
from .pointt import Resource
from .rrc_energy import HEAT_SOURCE_TYPE_PATH
from .write_service import guard_rule
from .writes import EnumWritePolicy, NumberWritePolicy, context_of
from .zone_climate import assigned_circuit
from .zone_controls import is_zone_control


def zone_guard_paths(
    coordinator: BoschBuderusDataUpdateCoordinator, path: str
) -> tuple[str, ...]:
    """A ConnectKey zone's mode or manual setpoint: the season and control
    type of the zone's heating circuit, as for the zone's climate entity;
    none for every other control or a zone without a circuit."""
    if not is_zone_control(path):
        return ()
    root = path.split("/", 3)
    circuit = assigned_circuit(coordinator, "/".join(root[:3]))
    if circuit is None:
        return ()
    return (f"{circuit}/currentSuWiMode", f"{circuit}/{CONTROL_TYPE}")


def write_guards(
    coordinator: BoschBuderusDataUpdateCoordinator,
    path: str,
    policy: object,
    *,
    include_target: bool = True,
    include_coupled: bool = True,
) -> tuple[Resource, ...] | None:
    """The current readings a write is checked against (``expected``).

    ``()`` for every other control. ``None`` when one of them exists but
    has no current reading: then nothing is written. Without
    ``include_coupled`` the other one of two coupled levels is left out (an
    entity reads it again with the write instead, ``fresh``). On the local
    way of an iCom plant without a usable cloud (P16.2) a guard counts as it
    is shown, its local or last valid reading, as in the write transaction;
    it is read live on the gateway before anything is sent. A guard the
    active access does not deliver (outside the positive list of the Open
    Web API, or refused by it) counts as one the plant does not have where
    its rule of B-044 releases it (``guard_rule``); else nothing is sent.
    """
    data = coordinator.data or {}
    local_way = _writes_locally(coordinator)
    guards: list[Resource] = []
    coupled = () if include_coupled else circuit_controls.coupled_paths(path, policy)
    for item in (
        *circuit_controls.guard_paths(path, policy),
        *zone_guard_paths(coordinator, path),
    ):
        if (item == path and not include_target) or item in coupled:
            continue
        if data.get(item) is None:
            continue
        if _lacks(coordinator, item):
            # ON-2-T3 (B-044): a guard the active access does not deliver
            # counts as one the plant does not have where its rule releases
            # it (the control type: an installer setting); any other one
            # still sends nothing (fail-closed).
            rule = guard_rule(item)
            if rule is not None and not rule.blocked:
                continue
            return None
        # X72: a guard held over a request of its own without an answer
        # counts as shown; the write reads it live before sending.
        snapshot = coordinator.write_snapshot(item)
        if local_way and not (
            snapshot is not None
            and snapshot.available
            and snapshot.freshness is Freshness.FRESH
        ):
            snapshot = coordinator.display_snapshot(item)
        if (
            not (coordinator.last_update_success or local_way)
            or snapshot is None
            or not snapshot.available
            or snapshot.freshness is not Freshness.FRESH
            or snapshot.resource.path != item
        ):
            return None
        guards.append(snapshot.resource)
    return tuple(guards)


def _lacks(coordinator: object, path: str) -> bool:
    """ON-2-T3: whether the active access does not deliver this guard:
    outside its positive list (the Open Web API) or refused by it."""
    refuses = getattr(coordinator, "refuses", None)
    return not offers(coordinator, path) or (
        callable(refuses) and refuses(path) is True
    )


def _writes_locally(coordinator: object) -> bool:
    """P16.2: whether the next change takes the local way first."""
    local = getattr(coordinator, "writes_locally", None)
    return callable(local) and bool(local())


def guards_current(
    coordinator: BoschBuderusDataUpdateCoordinator, path: str, policy: object
) -> bool:
    """X72: whether a change of this setting finds its guards as it needs
    them (``write_guards``), for the availability of its entity. After a
    failed cycle the display hold decides instead: the entity stays shown,
    and a change is refused with the cloud's reason (``refuse_in_hold``)."""
    if not coordinator.last_update_success and not _writes_locally(coordinator):
        return True
    return (
        write_guards(
            coordinator, path, policy, include_target=False, include_coupled=False
        )
        is not None
    )


def offered_on(coordinator: BoschBuderusDataUpdateCoordinator, path: str) -> bool:
    """``circuit_controls.offered`` with the coordinator's current readings."""
    data = coordinator.data or {}
    context = context_of(coordinator)
    readings = {
        item: snapshot.resource
        for item, snapshot in data.items()
        if item.startswith("/heatingCircuits/")
    }
    # Gas and oil: on a room controller after its heat source type.
    prices = {
        item: snapshot.resource
        for item, snapshot in data.items()
        if hybrid_controls.is_price_path(item) or item == HEAT_SOURCE_TYPE_PATH
    }
    heat_sources = {
        item: snapshot.resource
        for item, snapshot in data.items()
        if item.startswith("/heatSources/")
    }
    return (
        circuit_controls.offered(path, readings)
        and hybrid_controls.offered(
            path,
            prices,
            rrc_plant=context.rrc_plant,
            update_required=context.hybrid_update_required,
        )
        and hc_controls_extra.offered(path, heat_sources)
    )


async def async_set_guarded(
    coordinator: BoschBuderusDataUpdateCoordinator,
    path: str,
    value: str | float,
    policy: EnumWritePolicy | NumberWritePolicy,
) -> None:
    """``control.async_set_control`` with the guards of the setting; the
    setting itself (and the other one of two coupled levels) is read again
    with them for its current limits and flags.

    A coupled level is no guard of an entity's write: two levels set at the
    same time (a scene) are written one after the other, each checked
    against the other's current reading. A zone whose circuit runs at
    constant values is only shown, as on the zone's climate entity.
    """
    guards = write_guards(
        coordinator, path, policy, include_target=False, include_coupled=False
    )
    if guards is None or (
        # P90: the other point of the heating curve is no guard (it is read
        # again with the write), but without a current reading of it the
        # order cannot be checked, so nothing is sent.
        policy in hc_controls_extra.CURVE_POLICIES
        and write_guards(coordinator, path, policy, include_target=False) is None
    ):
        if (down := cloud_down_error(coordinator)) is not None:
            raise down
        raise ServiceValidationError(
            translation_domain=DOMAIN, translation_key="write_validation_failed"
        )
    if is_zone_control(path) and any(
        guard.path.endswith(f"/{CONTROL_TYPE}") and guard.value == CONSTANT_CONTROL
        for guard in guards
    ):
        raise ServiceValidationError(
            translation_domain=DOMAIN, translation_key=CONSTANT_CONTROL_REFUSAL
        )
    await async_set_control(
        coordinator,
        path,
        value,
        policy,
        expected=guards,
        fresh=_target(coordinator, path, policy),
    )


def _target(
    coordinator: BoschBuderusDataUpdateCoordinator, path: str, policy: object
) -> tuple[Resource, ...]:
    """The last reading of a heating circuit setting or a zone control and of
    the other one of two coupled levels, read again before the write; none
    for every other control."""
    data = coordinator.data or {}
    if not circuit_controls.guard_paths(path, policy) and not is_zone_control(path):
        return ()
    return tuple(
        snapshot.resource
        for item in (path, *circuit_controls.coupled_paths(path, policy))
        if (snapshot := data.get(item)) is not None
    )


def circuit_control_diagnostics(
    coordinator: BoschBuderusDataUpdateCoordinator,
) -> dict[str, object]:
    """Counts and types only: how many temperature levels have a name that
    is not operated, how many paths of the boost, cooling and further circuit
    settings exist (``hc_controls_extra``), and whether the iCom tariff paths
    exist (no values)."""
    resources = coordinator.resources
    context = context_of(coordinator)
    return {
        # I194: a level the plant operates with a control of its own (the
        # levels of an EMS1 or CAN bus) is no unknown level.
        "unknown_temperature_levels": circuit_controls.unknown_level_count(
            resources,
            lambda path: (
                (resource := resources.get(path)) is not None
                and policy_for(resource, context) is not None
            ),
        ),
        "extra_settings": hc_controls_extra.diagnostics(resources),
        "variable_tariff": variable_tariff.diagnostics(
            resources,
            variable_tariff.ICOM_TARIFF_PATHS
            if is_icom_gateway(coordinator.gateway)
            else (),
        ),
        # P11.5: the last request for the optimised hours (no values).
        "optimised_hours": coordinator.tbso_hours.diagnostics()
        if is_icom_gateway(coordinator.gateway)
        else None,
        # F-07: the last request for the price list of the day (no prices).
        "price_day": coordinator.price_day.diagnostics()
        if not is_icom_gateway(coordinator.gateway)
        else None,
        # X142: room setpoints of 0 °C in auto held or shown as off (counts).
        "setpoint_transitions": coordinator.setpoint_transitions.diagnostics()
        if not is_icom_gateway(coordinator.gateway)
        else None,
    }
