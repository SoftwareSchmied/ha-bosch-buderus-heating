"""Safe string-backed PointT switches."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Final

from homeassistant.components.switch import SwitchEntity, SwitchEntityDescription
from homeassistant.const import EntityCategory, Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from . import (
    BoschBuderusConfigEntry,
    family_controls,
    hybrid_settings,
    rrc_contract_system,
    rrc_contracts,
    rrc_platforms,
    variable_tariff_controls,
    ventilation_controls,
    zone_child_lock,
)
from .aircon_entities import track_aircon_switches
from .bacon import purifier
from .bacon.dry_entities import track_entities as track_dry_entities
from .bacon.platforms import track_more as track_bacon_more
from .bacon.purifier_entities import (
    BaconPurifierSwitch,
)
from .bacon.purifier_entities import (
    track_entities as track_purifier_entities,
)
from .bacon.rac_entities import track_features as track_rac_features
from .circuit_control_writes import async_set_guarded, guards_current
from .control import async_set_control, track_control_entities
from .control_presentation import control_category, control_icon, control_name
from .coordinator import (
    BoschBuderusDataUpdateCoordinator,
    Freshness,
    ResourceSnapshot,
)
from .device import device_info_for_resource
from .dhw_combi import COMBI_DURATION, combi_duration
from .entity_keys import semantic_key as _semantic_key
from .firmware_controls import track_firmware_controls
from .hc_controls_extra import switch_key
from .held_readings import controls_usable, held_snapshot
from .platform_scope import PlatformScope, setup_platform
from .pointt import Resource
from .resource_catalog import resource_name
from .tbso_switch import track_tariff_optimisation_switch
from .wallbox_entities import track_wallbox_entities
from .write_confirmation import awaiting_attributes
from .writes import (
    CHARGE_DURATION_POLICY,
    POOL_ENABLED_POLICY,
    SMART_FUNCTION_POLICY,
    SOFTENER_HOLIDAY_POLICY,
    STRING_SWITCH_POLICIES,
    ControlContext,
    EnumWritePolicy,
    assess_control,
    context_of,
    enum_policy_for_resource,
)


@dataclass(frozen=True, kw_only=True)
class BoschBuderusSwitchEntityDescription(SwitchEntityDescription):
    """Describe one on/off string resource."""

    resource_path: str
    write_policy: EnumWritePolicy
    on_value: str
    off_value: str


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
    setup_platform(entry, Platform.SWITCH, async_add_entities, _setup_entities)


def _setup_entities(
    entry: PlatformScope,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Create switches only from exact current capability metadata."""
    track_wallbox_entities(Platform.SWITCH, entry, async_add_entities)
    track_aircon_switches(entry, async_add_entities)
    if (account := entry.bacon) is not None:
        track_dry_entities(entry, account, async_add_entities, "switch")
        track_purifier_entities(
            entry, account, async_add_entities, BaconPurifierSwitch, purifier.SWITCHES
        )
        track_rac_features(entry, account, async_add_entities)
        track_bacon_more(entry, account, async_add_entities, "switch")
    for coordinator in entry.coordinators:
        track_control_entities(
            entry,
            coordinator,
            async_add_entities,
            build_switch_descriptions,
            BoschBuderusSwitch,
        )
        # R-29: the SmartGrid tariff optimisation of an iCom gateway.
        track_tariff_optimisation_switch(entry, coordinator, async_add_entities)
        # R-36: the automatic firmware updates (disabled by default).
        track_firmware_controls(entry, coordinator, async_add_entities, Platform.SWITCH)
        rrc_platforms.track(Platform.SWITCH, entry, coordinator, async_add_entities)


# Switches that no area, floor or device call should flip together with the
# rest: a scene that switches everything off or on must not start the away or
# holiday mode. They keep unique ID, entity ID, name and enabled state; only
# the category changes. Extra hot water and the pool stay without a category.
CONFIG_SWITCH_KEYS: Final = frozenset(
    {
        "reduce_temperature_on_alarm",
        "wddw2_holiday_mode",
        "softener_holiday_mode",
        "away_mode",
        "smart_function_enabled",
    }
)


def build_switch_descriptions(
    resources: Mapping[str, Resource],
    context: ControlContext | None = None,
) -> tuple[BoschBuderusSwitchEntityDescription, ...]:
    """Build the released string-backed switches and, on an RRC controller,
    the switches of its contracts (S11)."""
    descriptions: list[BoschBuderusSwitchEntityDescription] = []
    for resource in resources.values():
        policy = enum_policy_for_resource(resource, context)
        if (
            policy is not None
            and rrc_contracts.owns(policy)
            and (values := policy.switch_values) is not None
            and assess_control(resource, context).supports_switch
        ):
            descriptions.append(_contract_switch(resource, policy, *values))
            continue
        if (
            policy is not None
            and (spec := family_controls.switch_spec(policy)) is not None
            and (values := policy.switch_values) is not None
            and assess_control(resource, context).supports_switch
        ):
            # P17: a switch of one device family (for example the pool
            # heating of an iCom gateway).
            descriptions.append(_family_switch(resource, policy, spec, *values))
            continue
        if (
            policy is not None
            and (
                key := switch_key(policy)
                or zone_child_lock.switch_key(policy)
                or variable_tariff_controls.switch_key(policy)
                # P22.2: the summer bypass release of a ventilation unit.
                or ventilation_controls.switch_key(policy)
                # R-04: the energy price reminder of a hybrid plant.
                or hybrid_settings.switch_key(policy)
            )
            is not None
            and assess_control(resource, context).supports_switch
        ):
            descriptions.append(_circuit_switch(resource, policy, key))
            continue
        if (
            policy not in STRING_SWITCH_POLICIES
            or not assess_control(resource, context).supports_switch
        ):
            continue
        tail = resource.path.rsplit("/", 1)[-1]
        key, name, on_value, off_value = {
            "holidayMode": ("wddw2_holiday_mode", "Urlaubsmodus", "on", "off"),
            "charge": ("extra_hot_water", "Extra-Warmwasser", "start", "stop"),
            "reduceTempOnAlarm": (
                "reduce_temperature_on_alarm",
                "Temperaturabsenkung bei Störung",
                "on",
                "off",
            ),
            "enabled": ("away_mode", "Abwesenheitsmodus", "on", "off"),
        }[tail]
        if policy is SOFTENER_HOLIDAY_POLICY:
            key, name = "softener_holiday_mode", "Urlaubsmodus"
        elif policy is POOL_ENABLED_POLICY:
            key, name = "pool_enabled", "Pool"
        elif policy is SMART_FUNCTION_POLICY:
            key, name = "smart_function_enabled", "Automatische Abwesenheit"
        descriptions.append(
            BoschBuderusSwitchEntityDescription(
                key=_semantic_key(resource.path, None),
                name=name,
                resource_path=resource.path,
                write_policy=policy,
                on_value=on_value,
                off_value=off_value,
                translation_key=key,
                icon=control_icon(resource.path),
                entity_registry_enabled_default=policy.enabled_by_default,
                entity_category=(
                    EntityCategory.CONFIG if key in CONFIG_SWITCH_KEYS else None
                ),
            )
        )
    return tuple(descriptions)


def _circuit_switch(
    resource: Resource, policy: EnumWritePolicy, key: str
) -> BoschBuderusSwitchEntityDescription:
    """A heating circuit switch of ``hc_controls_extra`` (boost, setpoint
    optimization, open window detection): a configuration entity; the icon
    comes from icons.json."""
    on_value, off_value = policy.switch_values or ("on", "off")
    return BoschBuderusSwitchEntityDescription(
        key=_semantic_key(resource.path, None),
        name=resource_name(resource.path),
        resource_path=resource.path,
        write_policy=policy,
        on_value=on_value,
        off_value=off_value,
        translation_key=key,
        entity_registry_enabled_default=policy.enabled_by_default,
        entity_category=EntityCategory.CONFIG,
    )


def _family_switch(
    resource: Resource,
    policy: EnumWritePolicy,
    spec: family_controls.EntitySpec,
    on_value: str,
    off_value: str,
) -> BoschBuderusSwitchEntityDescription:
    """A switch of a device family policy, with the unique ID of a generic
    switch on the same path."""
    return BoschBuderusSwitchEntityDescription(
        key=_semantic_key(resource.path, None),
        name=resource_name(resource.path),
        resource_path=resource.path,
        write_policy=policy,
        on_value=on_value,
        off_value=off_value,
        translation_key=spec.key,
        icon=spec.icon,
        entity_registry_enabled_default=policy.enabled_by_default,
        entity_category=EntityCategory.CONFIG if spec.config else None,
    )


def _contract_switch(
    resource: Resource, policy: EnumWritePolicy, on_value: str, off_value: str
) -> BoschBuderusSwitchEntityDescription:
    """An RRC contract switch, with the unique ID of a generic one."""
    path = resource.path
    return BoschBuderusSwitchEntityDescription(
        key=_semantic_key(path, None),
        name=rrc_contract_system.switch_label(path, "de")
        or rrc_contracts.name(path, "de")
        or resource_name(path),
        resource_path=path,
        write_policy=policy,
        on_value=on_value,
        off_value=off_value,
        translation_key=rrc_contracts.entity_key(path, Platform.SWITCH.value),
        icon=control_icon(path, contract=True),
        entity_registry_enabled_default=policy.enabled_by_default,
        entity_category=control_category(path, contract=True),
    )


class BoschBuderusSwitch(
    CoordinatorEntity[BoschBuderusDataUpdateCoordinator],
    SwitchEntity,
):
    """Represent one string-backed switch with confirmed writes."""

    _attr_has_entity_name = True
    entity_description: BoschBuderusSwitchEntityDescription

    def __init__(
        self,
        coordinator: BoschBuderusDataUpdateCoordinator,
        description: BoschBuderusSwitchEntityDescription,
    ) -> None:
        super().__init__(coordinator)
        self.entity_description = description
        contract = rrc_contracts.owns(description.write_policy)
        language = coordinator.hass.config.language
        display_name = (
            variable_tariff_controls.switch_label(description.write_policy, language)
            # R-01: a switch named apart from its reading.
            or (
                contract
                and (
                    rrc_contract_system.switch_label(
                        description.resource_path, language
                    )
                    or rrc_contracts.name(description.resource_path, language)
                )
            )
            or resource_name(description.resource_path, language=language)
        )
        self._attr_name = control_name(
            coordinator, description.resource_path, display_name, contract=contract
        )
        self._attr_unique_id = (
            f"{coordinator.gateway.gateway_id}:{description.key}:control"
        )

    @property
    def available(self) -> bool:
        snapshot = self._snapshot
        return (
            controls_usable(self.coordinator)
            and snapshot is not None
            and snapshot.available
            and snapshot.freshness is Freshness.FRESH
            and assess_control(
                snapshot.resource, context_of(self.coordinator)
            ).supports_switch
            and enum_policy_for_resource(
                snapshot.resource, context_of(self.coordinator)
            )
            is self.entity_description.write_policy
            # X72: and the guards a change is checked against are current.
            and guards_current(
                self.coordinator,
                self.entity_description.resource_path,
                self.entity_description.write_policy,
            )
        )

    @property
    def is_on(self) -> bool | None:
        snapshot = self._snapshot
        if (
            snapshot is None
            or not snapshot.resource.has_value
            or not isinstance(snapshot.resource.value, str)
        ):
            return None
        value = snapshot.resource.value
        description = self.entity_description
        if description.write_policy.off_reads_any:
            # R-15: on only for the on value (any letter case), else off.
            return value.strip().casefold() == description.on_value.casefold()
        # S-20: a reading that confirms a value (such as "true" for "on")
        # shows that state; any other reading stays unknown.
        if description.write_policy.confirms(value, description.on_value):
            return True
        if description.write_policy.confirms(value, description.off_value):
            return False
        return None

    async def async_turn_on(self, **kwargs: Any) -> None:
        del kwargs
        await self._async_set(self.entity_description.on_value)

    async def async_turn_off(self, **kwargs: Any) -> None:
        del kwargs
        await self._async_set(self.entity_description.off_value)

    async def _async_set(self, value: str) -> None:
        path = self.entity_description.resource_path
        if (duration := combi_duration(self.coordinator, path, value)) is not None:
            # P09.3: a combination boiler gets one hour first; a refused or
            # unconfirmed duration starts nothing.
            await async_set_control(
                self.coordinator,
                duration.path,
                COMBI_DURATION,
                CHARGE_DURATION_POLICY,
                fresh=(duration,),
            )
        # X72: boost, setpoint optimization and window detection of a
        # heating circuit read their guards again, as the number, the select
        # and the controls dialog do; every other switch writes as before.
        await async_set_guarded(
            self.coordinator, path, value, self.entity_description.write_policy
        )

    @property
    def extra_state_attributes(self) -> Mapping[str, object] | None:
        # I194: a sent change that awaits confirmation.
        return awaiting_attributes(
            self.coordinator, self.entity_description.resource_path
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
