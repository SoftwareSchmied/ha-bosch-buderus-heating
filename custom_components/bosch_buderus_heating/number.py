"""Safe numeric PointT controls."""

from __future__ import annotations

import math
from collections.abc import Callable, Mapping
from dataclasses import dataclass

from homeassistant.components.number import (
    NumberDeviceClass,
    NumberEntityDescription,
    NumberMode,
)
from homeassistant.const import PERCENTAGE, Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from . import (
    BoschBuderusConfigEntry,
    circuit_controls,
    family_controls,
    gateway_settings,
    hybrid_controls,
    hybrid_settings,
    legacy_bus_controls,
    rrc_contracts,
    rrc_platforms,
    setpoint_off,
    tank_controls,
)
from .aircon_entities import track_aircon_numbers
from .bacon import purifier
from .bacon.platforms import track_more as track_bacon_more
from .bacon.purifier_entities import (
    BaconPurifierNumber,
    BaconPurifierTimer,
)
from .bacon.purifier_entities import (
    track_entities as track_purifier_entities,
)
from .bacon.rac_entities import track_entities as track_rac_entities
from .charge_duration import scale_is_unclear
from .circuit_control_writes import async_set_guarded, guards_current, offered_on
from .circuit_controls import display_minimum, offered
from .control import HeldCapabilities, track_control_entities
from .control_presentation import (
    control_category,
    control_icon,
    control_name,
)
from .coordinator import (
    BoschBuderusDataUpdateCoordinator,
    Freshness,
    ResourceSnapshot,
)
from .device import device_info_for_resource
from .entity_keys import semantic_key as _semantic_key
from .hc_controls_extra import (
    BOOST_DURATION_POLICY,
    ROOM_INFLUENCE_POLICY,
    number_identity,
    room_influence_unit,
)
from .hc_controls_extra import icon as extra_icon
from .held_readings import controls_usable, held_snapshot
from .icom_profile import is_icom_gateway
from .number_temperature import TemperatureNumber, temperature_device_class
from .platform_scope import PlatformScope, setup_platform
from .pointt import Resource
from .resource_catalog import resource_name
from .system_controls_extra import DURATION_POLICIES as SYSTEM_DURATION_POLICIES
from .system_controls_extra import icon as system_icon
from .system_controls_extra import number_identity as system_number_identity
from .unit_contracts import DURATION_UNITS, TEMPERATURE_UNITS
from .variable_tariff_numbers import track_variable_tariff_numbers
from .ventilation_controls import (
    SUMMER_BYPASS_DURATION_POLICY,
    VENTILATION_LEVEL_POLICY,
    level_unit,
)
from .ventilation_controls import number_identity as ventilation_number_identity
from .wallbox_entities import track_wallbox_entities
from .write_confirmation import awaiting_attributes
from .writes import (
    ControlContext,
    NumberWritePolicy,
    assess_control,
    context_of,
    number_policy_for_resource,
    with_fallback_bounds,
)


def _native_unit(unit: str | None) -> str | None:
    if (temperature := TEMPERATURE_UNITS.get(unit or "")) is not None:
        return temperature
    return {**DURATION_UNITS, "%": PERCENTAGE}.get(unit or "")


@dataclass(frozen=True, kw_only=True)
class BoschBuderusNumberEntityDescription(NumberEntityDescription):
    """Describe one bounded numeric PointT control."""

    resource_path: str
    write_policy: NumberWritePolicy


# Writes already run one at a time per gateway under the write lock: an
# overlapping change waits for it (at most 75 seconds, then it is reported
# as busy and nothing is sent) and then runs with its own deadline. Home
# Assistant's per-platform limit would only add a second queue, so no limit
# is set here.
PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant,
    entry: BoschBuderusConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    setup_platform(entry, Platform.NUMBER, async_add_entities, _setup_entities)


def _setup_entities(
    entry: PlatformScope,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Create numeric controls only from matching live metadata."""
    track_wallbox_entities(Platform.NUMBER, entry, async_add_entities)
    track_aircon_numbers(entry, async_add_entities)
    if (account := entry.bacon) is not None:
        track_purifier_entities(
            entry, account, async_add_entities, BaconPurifierNumber, purifier.NUMBERS
        )
        track_purifier_entities(
            entry, account, async_add_entities, BaconPurifierTimer, purifier.TIMERS
        )
        track_rac_entities(entry, account, async_add_entities, "number")
        track_bacon_more(entry, account, async_add_entities, "number")
    for coordinator in entry.coordinators:
        track_control_entities(
            entry,
            coordinator,
            async_add_entities,
            _builder(coordinator),
            BoschBuderusNumber,
        )
        # P11.6: the heating setpoints of the variable tariff of a K30/K40.
        track_variable_tariff_numbers(entry, coordinator, async_add_entities)
        rrc_platforms.track(Platform.NUMBER, entry, coordinator, async_add_entities)


def _builder(
    coordinator: BoschBuderusDataUpdateCoordinator,
) -> Callable[
    [Mapping[str, Resource], ControlContext],
    tuple[BoschBuderusNumberEntityDescription, ...],
]:
    """The number builder of one coordinator, with all its discovered
    resources for the defaults that depend on other paths (I194)."""

    def build(
        resources: Mapping[str, Resource], context: ControlContext
    ) -> tuple[BoschBuderusNumberEntityDescription, ...]:
        return build_number_descriptions(resources, context, coordinator.resources)

    return build


def build_number_descriptions(
    resources: Mapping[str, Resource],
    context: ControlContext | None = None,
    discovered: Mapping[str, Resource] | None = None,
) -> tuple[BoschBuderusNumberEntityDescription, ...]:
    """Build controls using the gateway's own bounds within safe envelopes.

    On an RRC controller its contracts' numbers join them (S11); a contract
    policy without an entity of its own (``create_entity``) adds none.
    ``discovered``: all resources the coordinator found, also those without
    a current reading (I194: the levels a circuit reports).
    """
    descriptions: list[BoschBuderusNumberEntityDescription] = []
    # I194: the reported heating circuit levels, worked out once when needed.
    levels: frozenset[str] | None = None
    for resource in resources.values():
        policy = number_policy_for_resource(resource, context)
        # S-01: a price without limits takes the policy's fallback.
        bounded = with_fallback_bounds(resource, policy) if policy else resource
        minimum, maximum = bounded.metadata.minimum, bounded.metadata.maximum
        if (
            policy is None
            or minimum is None
            or maximum is None
            or not policy.create_entity
            # The cooling threshold only while the circuit offers cooling.
            or not offered(resource.path, resources)
            # Gas and oil: on a room controller after its heat source type.
            or not hybrid_controls.offered(
                resource.path,
                resources,
                rrc_plant=context is not None and context.rrc_plant,
                update_required=context is not None and context.hybrid_update_required,
            )
        ):
            continue
        contract = rrc_contracts.owns(policy)
        if contract:
            key = rrc_contracts.entity_key(resource.path, Platform.NUMBER.value)
            name = rrc_contracts.name(resource.path, "de") or resource_name(
                resource.path
            )
        elif (family := family_controls.number_spec(policy)) is not None:
            # P17: a number of one device family (for example a WDDW2).
            key, name = family.key, resource_name(resource.path)
        else:
            key, name = (
                number_identity(resource.path)
                or system_number_identity(resource.path)
                or ventilation_number_identity(resource.path)
                or _identity(resource.path)
            )
        assessment = assess_control(resource, context)
        unit = _policy_unit(policy, assessment.unit)
        if levels is None and family_controls.follows_levels(policy):
            levels = legacy_bus_controls.reported_levels(resources, discovered or {})
        descriptions.append(
            BoschBuderusNumberEntityDescription(
                key=_semantic_key(resource.path, None),
                name=name,
                resource_path=resource.path,
                write_policy=policy,
                native_min_value=display_minimum(
                    policy,
                    minimum if assessment.minimum is None else assessment.minimum,
                    assessment.ui_step,
                ),
                native_max_value=maximum
                if assessment.maximum is None
                else assessment.maximum,
                native_step=assessment.ui_step,
                native_unit_of_measurement=unit,
                device_class=policy_device_class(policy, unit),
                mode=NumberMode.BOX,
                # The heating circuit settings take theirs from icons.json.
                icon=None
                if circuit_controls.icon(resource.path)
                or extra_icon(resource.path)
                or system_icon(resource.path)
                else control_icon(resource.path, numeric=True, contract=contract),
                entity_category=control_category(
                    resource.path, numeric=True, contract=contract
                ),
                translation_key=key,
                # I194: the permanent levels of an EMS1 circuit per circuit.
                entity_registry_enabled_default=family_controls.enabled_by_default(
                    policy, resource.path, levels or ()
                )
                and not scale_is_unclear(resource.path, resource.metadata),
            )
        )
    return tuple(descriptions)


def policy_device_class(
    policy: NumberWritePolicy, unit: str | None
) -> NumberDeviceClass | None:
    """``temperature`` for a temperature setting shown in a temperature unit.

    All temperature settings of the write policies are absolute
    temperatures (setpoints, levels, limits, outdoor thresholds).
    """
    if (
        policy is BOOST_DURATION_POLICY
        or policy is SUMMER_BYPASS_DURATION_POLICY
        or policy in SYSTEM_DURATION_POLICIES
    ):
        return NumberDeviceClass.DURATION if unit in {"s", "min", "h"} else None
    return temperature_device_class(unit) if policy.unit == "C" else None


def _policy_unit(policy: NumberWritePolicy, unit: str | None) -> str | None:
    """The unit shown: a contract's override ("" for none), else the
    resource's."""
    if policy.ui_unit_override is not None:
        return policy.ui_unit_override or None
    if policy is ROOM_INFLUENCE_POLICY:
        # P90: a temperature difference, K also for a Celsius spelling.
        return room_influence_unit(unit)
    if policy is VENTILATION_LEVEL_POLICY:
        # R-28: the air flow of a level in % or m³/h, as reported.
        return level_unit(unit)
    if policy.free_unit:
        # A price: the unit the plant reports, none when it reports none.
        return hybrid_controls.display_unit(unit)
    return _native_unit(unit)


class BoschBuderusNumber(
    HeldCapabilities,
    CoordinatorEntity[BoschBuderusDataUpdateCoordinator],
    TemperatureNumber,
):
    """Represent one numeric setting confirmed by PointT read-back."""

    _attr_has_entity_name = True
    entity_description: BoschBuderusNumberEntityDescription
    # O30: the unit of the last reading, kept while there is none.
    _held_unit: str | None = None

    def __init__(
        self,
        coordinator: BoschBuderusDataUpdateCoordinator,
        description: BoschBuderusNumberEntityDescription,
    ) -> None:
        super().__init__(coordinator)
        self.entity_description = description
        contract = rrc_contracts.owns(description.write_policy)
        language = coordinator.hass.config.language
        label = contract and rrc_contracts.name(description.resource_path, language)
        # A zone control of a room controller is named like its reading
        # (resource_name), the value it shows and changes.
        display_name = label or resource_name(
            description.resource_path, language=language
        )
        self._attr_name = control_name(
            coordinator, description.resource_path, display_name, contract=contract
        )
        self._attr_unique_id = (
            f"{coordinator.gateway.gateway_id}:{description.key}:control"
        )

    def _policy(self, resource: Resource) -> NumberWritePolicy | None:
        return number_policy_for_resource(resource, context_of(self.coordinator))

    @property
    def available(self) -> bool:
        snapshot = self._snapshot
        return (
            controls_usable(self.coordinator)
            and snapshot is not None
            and snapshot.available
            and snapshot.freshness is Freshness.FRESH
            # X72: the policy this entity writes with, as the write checks it;
            # a path that assesses to another policy now would refuse every
            # write until the entry is reloaded.
            and self._policy(snapshot.resource) == self.entity_description.write_policy
            and offered_on(self.coordinator, self.entity_description.resource_path)
            # X72: and the guards a change is checked against are current.
            and guards_current(
                self.coordinator,
                self.entity_description.resource_path,
                self.entity_description.write_policy,
            )
        )

    @property
    def native_min_value(self) -> float:
        snapshot = self._snapshot
        if snapshot is not None and (policy := self._policy(snapshot.resource)):
            # The limits of the control (full hours of a duration, P09.2).
            minimum = assess_control(
                snapshot.resource, context_of(self.coordinator)
            ).minimum
            if minimum is not None:
                return display_minimum(policy, minimum, self.native_step)
        return super().native_min_value

    @property
    def native_max_value(self) -> float:
        snapshot = self._snapshot
        if snapshot is not None and self._policy(snapshot.resource):
            maximum = assess_control(
                snapshot.resource, context_of(self.coordinator)
            ).maximum
            if maximum is not None:
                return maximum
        return super().native_max_value

    @property
    def native_value(self) -> float | None:
        snapshot = self._snapshot
        if (
            snapshot is None
            or not snapshot.resource.has_value
            or isinstance(snapshot.resource.value, bool)
        ):
            return None
        if self._reported_off(snapshot):
            return None  # P10.2: the setpoint "off", not a temperature
        value = snapshot.resource.value
        return (
            float(value)
            if isinstance(value, int | float) and math.isfinite(value)
            else None
        )

    @property
    def extra_state_attributes(self) -> Mapping[str, object] | None:
        snapshot = self._snapshot
        awaiting = awaiting_attributes(
            self.coordinator, self.entity_description.resource_path
        )
        if snapshot is not None and self._reported_off(snapshot):
            return {**setpoint_off.off_attributes(), **(awaiting or {})}
        return awaiting

    def _reported_off(self, snapshot: ResourceSnapshot) -> bool:
        """P10.2: the value equals the reported "off" of its state list, or
        is 0 on a room setpoint of an iCom circuit without the mode "off".
        Writing stays as it is (the reported limits)."""
        if not snapshot.available:
            return False
        resource = snapshot.resource
        icom = is_icom_gateway(getattr(self.coordinator, "gateway", None))
        mode = None
        if icom and (path := setpoint_off.mode_path(resource.path)):
            reading = (self.coordinator.data or {}).get(path)
            mode = reading.resource if reading is not None else None
        return setpoint_off.reported_off(resource, icom=icom, mode=mode)

    @property
    def native_step(self) -> float | None:
        snapshot = self._snapshot
        if snapshot is not None:
            step = assess_control(
                snapshot.resource, context_of(self.coordinator)
            ).ui_step
            if step is not None:
                return step
        return super().native_step

    @property
    def native_unit_of_measurement(self) -> str | None:
        snapshot = self._snapshot
        if snapshot is not None:
            unit = _policy_unit(
                self.entity_description.write_policy,
                assess_control(snapshot.resource, context_of(self.coordinator)).unit,
            )
            self._held_unit = unit
            return unit
        if self._held_unit is not None:
            return self._held_unit
        return super().native_unit_of_measurement

    async def async_set_native_value(self, value: float) -> None:
        # The settings of a heating circuit read their guards again.
        await async_set_guarded(
            self.coordinator,
            self.entity_description.resource_path,
            value,
            self.entity_description.write_policy,
        )

    @property
    def device_info(self) -> DeviceInfo:
        return device_info_for_resource(
            self.coordinator, self.entity_description.resource_path
        )

    @property
    def _snapshot(self) -> ResourceSnapshot | None:
        # H-B3-2: over a short cloud blip the last good reading stays shown.
        return held_snapshot(
            self.coordinator, self.entity_description.resource_path, awaiting=True
        )


def _number_identity(path: str) -> tuple[str, str]:
    tail = path.rsplit("/", 1)[-1]
    return {
        "manualTemperatureHeating": ("manual_room_setpoint", "Manueller Heizsollwert"),
        "saltLevelAlarm": ("softener_salt_threshold", "Salz-Warnschwelle"),
        "singleRegAppoint": ("softener_regeneration_delay", "Regeneration planen"),
        "manualRoomSetpoint": ("manual_room_setpoint", "Manueller Sollwert"),
        "maxFlowTemp": (
            "maximum_supply_temperature",
            "Maximale Vorlauftemperatur",
        ),
        "comfort2": ("heating_temperature", "Heizen"),
        "eco": (
            ("hot_water_eco_plus", "Startschwelle Eco+")
            if path.startswith("/dhwCircuits/")
            else ("reduced_temperature", "Absenken")
        ),
        "chargeDuration": ("extra_hot_water_duration", "Dauer Extra-Warmwasser"),
        "singleChargeSetpoint": (
            "extra_hot_water_setpoint",
            "Solltemperatur Extra-Warmwasser",
        ),
        "high": ("hot_water_comfort", "Startschwelle Komfort"),
        "low": ("hot_water_eco", "Startschwelle Eco"),
        "setpointTemp": ("pool_setpoint_temperature", "Pool-Solltemperatur"),
        "maxRunTime": ("filter_maximum_run_time", "Maximale Filterlaufzeit"),
        "suWiThreshold": ("summer_winter_threshold", "Heizgrenze Außentemperatur"),
        "roomTempSetpoint": ("cooling_room_setpoint", "Kühlen: Raum-Solltemperatur"),
        "outdoorThreshold": (
            "cooling_outdoor_threshold",
            "Kühlen: Außentemperaturgrenze",
        ),
        "awayTemperature": ("away_temperature", "Abwesenheitstemperatur"),
        "on": ("cooling_temperature", "Kühltemperatur"),
    }[tail]


def _identity(path: str) -> tuple[str, str]:
    if (key := hybrid_controls.PRICE_KEYS.get(path)) is not None:
        return key, resource_name(path)
    if path == hybrid_settings.BIVALENCE_PATH:
        return hybrid_settings.BIVALENCE_KEY, resource_name(path)
    if (key := tank_controls.number_key(path)) is not None:
        return key, resource_name(path)
    if (key := gateway_settings.number_key(path)) is not None:
        return key, resource_name(path)  # R-35
    return _number_identity(path)
