"""Conservatively released PointT controls."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from functools import partial

from homeassistant.components.select import SelectEntity, SelectEntityDescription
from homeassistant.const import EntityCategory, Platform
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from . import (
    BoschBuderusConfigEntry,
    dhw_disinfection,
    family_controls,
    hybrid_controls,
    low_noise_start,
    rrc_contracts,
    rrc_platforms,
    variable_tariff_controls,
    zone_settings,
)
from .aircon_entities import track_aircon_selects
from .bacon.purifier_entities import (
    BaconPurifierColor,
)
from .bacon.purifier_entities import (
    track_entities as track_purifier_entities,
)
from .circuit_control_writes import async_set_guarded, guards_current
from .circuit_controls import SUMMER_WINTER_MODE_POLICY, SUMMER_WINTER_VALUES
from .const import DOMAIN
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
from .entity_resources import fresh_resource
from .enum_translation import writable_enum_options
from .gateway_time_zone import GatewayTimeZoneSelect
from .gateway_time_zone import descriptions as time_zone_descriptions
from .hc_controls_extra import (
    CONTROL_TYPE_POLICY,
    COOLING_MODE_POLICY,
    COOLING_MODES,
    PROGRAM_B_RELEASE_POLICY,
    PROGRAM_B_RELEASE_VALUES,
)
from .held_readings import controls_usable, held_snapshot
from .i18n import localize
from .icon_translations import TRANSLATED_SELECT_ICONS
from .legacy_bus_controls import (
    CAN_DHW_ACTIVATED_LEVELS,
    CAN_DHW_MODES,
    CAN_HC_MODES,
    EMS1_DHW_MODES,
    EMS1_HC_MODES,
)
from .platform_scope import PlatformScope, setup_platform
from .pointt import Resource
from .program_names import k30_k40_gateway
from .resource_catalog import resource_name
from .rrc_select import RrcProgramSelect
from .rrc_select import descriptions as rrc_descriptions
from .switch_program_select import SwitchProgramSelect
from .switch_program_select import descriptions as switch_program_descriptions
from .switch_program_selection import ACTIVE_SWITCH_PROGRAM_POLICY
from .system_controls_extra import selection_key as system_selection_key
from .time_zone_names import async_load_zone_names
from .ventilation_controls import VENTILATION_OPERATION_MODES
from .ventilation_controls import selection_key as ventilation_selection_key
from .wallbox_entities import track_wallbox_entities
from .wddw2_controls import WDDW2_OPERATION_MODE_POLICY, WDDW2_OPERATION_MODES
from .wddw2_presets import MANUAL, async_set_mode
from .write_confirmation import awaiting_attributes
from .writes import (
    AUXILIARY_HEATER_OPERATION_MODE_POLICY,
    DHW_OPERATION_MODE_POLICY,
    HEATING_CIRCUIT_OPERATION_MODE_POLICY,
    RRC_OPERATION_MODE_POLICY,
    SEASON_SWITCHING_POLICY,
    SILENT_MODE_POLICY,
    STRING_SWITCH_POLICIES,
    VENTILATION_OPERATION_MODE_POLICY,
    ZONE_OPERATION_MODE_POLICY,
    ControlContext,
    EnumWritePolicy,
    assess_control,
    context_of,
    enum_policy_for_resource,
    is_switch_policy,
)
from .zone_device_assignment import ZoneAssignmentSelect
from .zone_device_assignment import descriptions as zone_assignment_descriptions


@dataclass(frozen=True, kw_only=True)
class BoschBuderusSelectEntityDescription(SelectEntityDescription):
    """Describe one verified-shape PointT enum control."""

    resource_path: str
    write_policy: EnumWritePolicy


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
    # L-21, R-34: the IANA names of the time zone selections, read once
    # outside the event loop before any selection is built.
    await async_load_zone_names(hass)
    setup_platform(entry, Platform.SELECT, async_add_entities, _setup_entities)


def _setup_entities(
    entry: PlatformScope,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Create controls only for verified enum capabilities."""
    track_wallbox_entities(Platform.SELECT, entry, async_add_entities)
    track_aircon_selects(entry, async_add_entities)
    if (account := entry.bacon) is not None:
        track_purifier_entities(
            entry,
            account,
            async_add_entities,
            BaconPurifierColor,
            {"light_color": "lightMode"},
        )
    for coordinator in entry.coordinators:
        track_control_entities(
            entry,
            coordinator,
            async_add_entities,
            # L-20: the symbol of a zone only on a K30/K40, like its name.
            partial(
                build_select_descriptions,
                k30_k40=k30_k40_gateway(coordinator.gateway.device_type),
            ),
            BoschBuderusSelect,
        )
        track_control_entities(
            entry,
            coordinator,
            async_add_entities,
            lambda resources, _context: rrc_descriptions(resources),
            RrcProgramSelect,
        )
        # L-19: the zone of a radio device of a K30/K40 zone controller.
        track_control_entities(
            entry,
            coordinator,
            async_add_entities,
            partial(
                zone_assignment_descriptions,
                k30_k40=k30_k40_gateway(coordinator.gateway.device_type),
            ),
            ZoneAssignmentSelect,
        )
        # Z1: the active weekly program, only with every program readable.
        track_control_entities(
            entry,
            coordinator,
            async_add_entities,
            switch_program_descriptions,
            SwitchProgramSelect,
        )
        # R-34: the time zone of a cloud gateway (disabled by default).
        track_control_entities(
            entry,
            coordinator,
            async_add_entities,
            time_zone_descriptions,
            GatewayTimeZoneSelect,
        )
        rrc_platforms.track(Platform.SELECT, entry, coordinator, async_add_entities)


def build_select_descriptions(
    resources: Mapping[str, Resource],
    context: ControlContext | None = None,
    *,
    k30_k40: bool = True,
) -> tuple[BoschBuderusSelectEntityDescription, ...]:
    """Expose only released enum capabilities with matching metadata.

    On an RRC controller its contracts' selections join them (S11). L-20:
    the symbol of a zone only where ``k30_k40`` says the gateway is a K30/K40
    (its reported device type), like the zone name and the zone assignment.
    """
    descriptions: list[BoschBuderusSelectEntityDescription] = []
    for resource in resources.values():
        assessment = assess_control(resource, context)
        policy = assessment.policy
        if (
            not assessment.eligible
            or not assessment.supports_select
            or not isinstance(policy, EnumWritePolicy)
            # Z1: a select of its own, which also checks the programs.
            or policy is ACTIVE_SWITCH_PROGRAM_POLICY
            # P14.9: written only by an entity of its own.
            or not policy.create_entity
            or (policy is zone_settings.ZONE_ICON_POLICY and not k30_k40)
            # P11.9: no hybrid strategy while the gateway needs an update.
            or not hybrid_controls.offered(
                resource.path,
                resources,
                update_required=context is not None and context.hybrid_update_required,
            )
        ):
            continue
        options: tuple[str, ...]
        contract = rrc_contracts.owns(policy)
        if contract:
            translation_key = (
                rrc_contracts.entity_key(resource.path, Platform.SELECT.value) or ""
            )
        elif policy is HEATING_CIRCUIT_OPERATION_MODE_POLICY:
            translation_key = "heating_circuit_operation_mode"
        elif policy is ZONE_OPERATION_MODE_POLICY:
            translation_key = "zone_operation_mode"
        elif policy is RRC_OPERATION_MODE_POLICY:
            translation_key = "rrc_user_mode"
        elif policy is DHW_OPERATION_MODE_POLICY:
            translation_key = "hot_water_operation_mode"
        elif policy is SILENT_MODE_POLICY:
            translation_key = "silent_mode"
        elif policy is SEASON_SWITCHING_POLICY:
            translation_key = "season_switching"
        elif policy is AUXILIARY_HEATER_OPERATION_MODE_POLICY:
            translation_key = "auxiliary_heater_operation_mode"
        elif policy is VENTILATION_OPERATION_MODE_POLICY:
            translation_key = "ventilation_operation_mode"
        elif policy is SUMMER_WINTER_MODE_POLICY:
            translation_key = "summer_winter_switching"
        elif policy is COOLING_MODE_POLICY:
            translation_key = "cooling_operation_mode"
        elif policy is CONTROL_TYPE_POLICY:
            # P90: the states of the control type sensor.
            translation_key = "heating_circuit_control_type"
        elif policy is PROGRAM_B_RELEASE_POLICY:
            # L-12: the release of time program B.
            translation_key = "heating_circuit_program_b_release"
        elif policy is hybrid_controls.STRATEGY_POLICY:
            translation_key = hybrid_controls.TRANSLATION_KEY
        elif (family := family_controls.select_spec(policy)) is not None:
            # P17: a selection of one device family (for example a WDDW2).
            translation_key = family.key
        elif (system_key := system_selection_key(policy)) is not None:
            translation_key = system_key
        elif (tariff_key := variable_tariff_controls.selection_key(policy)) is not None:
            translation_key = tariff_key
        elif (demand_key := ventilation_selection_key(policy)) is not None:
            # R-28: the demand sensitivity of a ventilation unit.
            translation_key = demand_key
        elif (td_key := dhw_disinfection.selection_key(policy)) is not None:
            # L-13: the thermal disinfection mode, disabled by default.
            translation_key = td_key
        elif policy is zone_settings.ZONE_ICON_POLICY:
            # L-20: the symbol of a zone; its codes are shown as advertised.
            translation_key = zone_settings.ICON_KEY
        else:
            translation_key = ""
        options = tuple(_option_map(resource, translation_key, policy, context))
        descriptions.append(
            BoschBuderusSelectEntityDescription(
                key=_semantic_key(resource.path, None)
                + (
                    ":options"
                    if policy in STRING_SWITCH_POLICIES
                    or (contract and is_switch_policy(policy))
                    else ""
                ),
                name=(contract and rrc_contracts.name(resource.path, "de"))
                or "Betriebsart",
                resource_path=resource.path,
                write_policy=policy,
                options=list(options),
                translation_key=translation_key or None,
                # Icons of the generic selects come from icons.json.
                icon=control_icon(resource.path, contract=contract)
                if contract or translation_key not in TRANSLATED_SELECT_ICONS
                else None,
                entity_category=EntityCategory.CONFIG
                if (family := family_controls.select_spec(policy)) is not None
                and family.config
                else control_category(resource.path, contract=contract),
                entity_registry_enabled_default=policy.enabled_by_default,
            )
        )
    return tuple(descriptions)


def _option_map(
    resource: Resource,
    translation_key: str,
    policy: EnumWritePolicy | None = None,
    context: ControlContext | None = None,
) -> dict[str, str]:
    """Retain familiar ordering and append every additional advertised code.

    A contract's option keys name its codes (``option_keys``).
    """
    advertised = assess_control(resource, context).options
    preferred = {
        "rrc_user_mode": ("manual", "clock"),
        "heating_circuit_operation_mode": ("off", "manual", "auto"),
        "zone_operation_mode": ("off", "manual", "auto"),
        "hot_water_operation_mode": (
            "Off",
            "low",
            "high",
            "ownprogram",
            "eco",
            "HCprogram",
        ),
        "silent_mode": ("off", "auto", "on"),
        "season_switching": ("off", "automatic", "forcedHeat", "forcedCool"),
        "auxiliary_heater_operation_mode": ("off", "manual", "auto"),
        "ventilation_operation_mode": VENTILATION_OPERATION_MODES,
        "summer_winter_switching": SUMMER_WINTER_VALUES,
        "cooling_operation_mode": COOLING_MODES,
        hybrid_controls.TRANSLATION_KEY: hybrid_controls.STRATEGIES,
        "wddw2_operation_mode": WDDW2_OPERATION_MODES,
        "legacy_bus_hc_operation_mode": (*EMS1_HC_MODES, *CAN_HC_MODES),
        "legacy_bus_dhw_operation_mode": (*EMS1_DHW_MODES, *CAN_DHW_MODES),
        "legacy_bus_activated_level": CAN_DHW_ACTIVATED_LEVELS,
        "heating_circuit_program_b_release": PROGRAM_B_RELEASE_VALUES,
        dhw_disinfection.TRANSLATION_KEY: dhw_disinfection.PREFERRED_OPTIONS,
    }.get(translation_key, ())
    ordered = tuple(value for value in preferred if value in advertised)
    ordered += tuple(value for value in advertised if value not in ordered)
    if (
        policy is not None
        and policy.show_current
        and isinstance(current := resource.value, str)
        and current
        and current.isprintable()
        and not any(policy.confirms(current, value) for value in ordered)
    ):
        # S-29, R-16: the current value, also when it is not offered; choosing
        # it sends nothing (``async_select_option``).
        ordered += (current,)
    if policy is not None and rrc_contracts.owns(policy):
        return writable_enum_options(
            translation_key, ordered, rrc_contracts.option_keys(resource.path)
        )
    if translation_key == hybrid_controls.TRANSLATION_KEY:
        # Two spellings of one strategy are one option (the first offered).
        return writable_enum_options(
            translation_key, ordered, hybrid_controls.STRATEGY_KEYS
        )
    return writable_enum_options(translation_key, ordered)


class BoschBuderusSelect(
    HeldCapabilities,
    CoordinatorEntity[BoschBuderusDataUpdateCoordinator],
    SelectEntity,
):
    """Set a PointT enum through a confirmed write transaction."""

    _attr_has_entity_name = True
    entity_description: BoschBuderusSelectEntityDescription

    def __init__(
        self,
        coordinator: BoschBuderusDataUpdateCoordinator,
        description: BoschBuderusSelectEntityDescription,
    ) -> None:
        super().__init__(coordinator)
        self.entity_description = description
        if description.write_policy is SILENT_MODE_POLICY:
            display_name = localize(
                coordinator.hass.config.language, "Flüstermodus", "Silent mode"
            )
        elif description.write_policy is AUXILIARY_HEATER_OPERATION_MODE_POLICY:
            display_name = localize(
                coordinator.hass.config.language,
                "Zuheizer-Betriebsart",
                "Auxiliary heater mode",
            )
        elif rrc_contracts.owns(description.write_policy) and (
            label := rrc_contracts.name(
                description.resource_path, coordinator.hass.config.language
            )
        ):
            display_name = label
        else:
            # Named like its reading (resource_name), the value it shows and
            # changes.
            display_name = resource_name(
                description.resource_path, language=coordinator.hass.config.language
            )
        self._attr_name = control_name(
            coordinator,
            description.resource_path,
            display_name,
            contract=rrc_contracts.owns(description.write_policy),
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
    def options(self) -> list[str]:
        return list(self._options_map)

    @property
    def _options_map(self) -> dict[str, str]:
        snapshot = self._snapshot
        if snapshot is None:
            return {}
        return _option_map(
            snapshot.resource,
            self.entity_description.translation_key or "",
            self.entity_description.write_policy,
            context_of(self.coordinator),
        )

    @property
    def current_option(self) -> str | None:
        snapshot = self._snapshot
        if (
            snapshot is None
            or not snapshot.resource.has_value
            or not isinstance(snapshot.resource.value, str)
        ):
            return None
        value = snapshot.resource.value
        options = self._options_map
        return next(
            (key for key, raw in options.items() if raw == value),
            # A reading that confirms an option, such as "off" for "Off".
            next(
                (
                    key
                    for key, raw in options.items()
                    if self.entity_description.write_policy.confirms(value, raw)
                ),
                None,
            ),
        )

    async def async_select_option(self, option: str) -> None:
        """Set the raw PointT enum and rely on the coordinator's read-back."""
        raw = self._options_map.get(option)
        if raw is None:
            raise ServiceValidationError(
                translation_domain=DOMAIN, translation_key="select_option_unavailable"
            )
        policy = self.entity_description.write_policy
        if policy.show_current and self._current_not_offered(raw):
            # S-29, R-16: the current value shown although it is not offered:
            # it is set already, nothing is sent.
            return
        if policy is WDDW2_OPERATION_MODE_POLICY and raw == MANUAL:
            # P92: "manual" of a WDDW2 with uses goes as its manual
            # temperature.
            # The reading shown when it is not current (a held blip): the
            # change refuses it there, and never sends a "manual" the device
            # would ignore.
            mode = fresh_resource(
                self.coordinator, self.entity_description.resource_path
            ) or (self._snapshot.resource if self._snapshot is not None else None)
            if mode is None or mode.references:
                raise ServiceValidationError(
                    translation_domain=DOMAIN,
                    translation_key="write_validation_failed",
                )
            await async_set_mode(self.coordinator, mode, raw, policy)
            return
        # N-04: a start of the low-noise operation writes the duration shown
        # now again once the mode is confirmed.
        duration = low_noise_start.remembered_duration(self.coordinator, policy, raw)
        # The settings of a heating circuit read their guards again.
        await async_set_guarded(
            self.coordinator,
            self.entity_description.resource_path,
            raw,
            self.entity_description.write_policy,
        )
        await low_noise_start.async_after_mode(self.coordinator, duration)

    def _current_not_offered(self, raw: str) -> bool:
        """Whether ``raw`` is the current value and not an offered one."""
        snapshot = self._snapshot
        if snapshot is None or snapshot.resource.value != raw:
            return False
        offered = assess_control(
            snapshot.resource, context_of(self.coordinator)
        ).options
        return raw not in offered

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


BoschBuderusOperationModeSelect = BoschBuderusSelect
