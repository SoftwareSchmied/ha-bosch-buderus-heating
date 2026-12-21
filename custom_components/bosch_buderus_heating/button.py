"""Explicit one-shot commands using the shared validated write transaction."""

from collections.abc import Mapping
from dataclasses import dataclass

from homeassistant.components.button import ButtonEntity, ButtonEntityDescription
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from . import BoschBuderusConfigEntry, rrc_contracts, rrc_platforms
from .aircon_entities import track_aircon_buttons
from .bacon import purifier
from .bacon.platforms import track_more as track_bacon_more
from .bacon.purifier_entities import BaconPurifierFilterReset
from .bacon.purifier_entities import track_entities as track_purifier_entities
from .control import async_set_control, track_control_entities
from .coordinator import BoschBuderusDataUpdateCoordinator, Freshness
from .device import device_info_for_resource, grouped_entity_name
from .firmware_controls import track_firmware_controls
from .heating_climate import track_temporary_clear_buttons
from .i18n import localize
from .platform_scope import PlatformScope, setup_platform
from .pointt import Resource
from .pointt_water_heater import track_setpoint_reset_buttons
from .variable_tariff_signoff import VariableTariffSignOff
from .variable_tariff_signoff import descriptions as sign_off_descriptions
from .wallbox_entities import track_wallbox_entities
from .wddw2_controls import WDDW2_RECIRCULATION_START_POLICY
from .writes import (
    SOFTENER_REGENERATION_POLICY,
    ControlContext,
    EnumWritePolicy,
    assess_control,
    context_of,
)
from .zone_climate import track_zone_clear_buttons


@dataclass(frozen=True, kw_only=True)
class BoschBuderusButtonEntityDescription(ButtonEntityDescription):
    """One command; the policy of a contract command (S11) or the
    regeneration start."""

    write_policy: EnumWritePolicy = SOFTENER_REGENERATION_POLICY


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
    setup_platform(entry, Platform.BUTTON, async_add_entities, _setup_entities)


def _setup_entities(
    entry: PlatformScope,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Expose only the reviewed regeneration start command, initially
    disabled, and the clear button of a heating circuit's temporary
    setpoint."""
    track_wallbox_entities(Platform.BUTTON, entry, async_add_entities)
    track_aircon_buttons(entry, async_add_entities)
    if (account := entry.bacon) is not None:
        # P21.5: the filter reset of an air purifier, disabled by default.
        track_purifier_entities(
            entry,
            account,
            async_add_entities,
            BaconPurifierFilterReset,
            {"filter_reset": purifier.FILTER_RESET},
        )
        track_bacon_more(entry, account, async_add_entities, "button")
    for coordinator in entry.coordinators:
        track_control_entities(
            entry,
            coordinator,
            async_add_entities,
            build_button_descriptions,
            BoschBuderusRegenerationButton,
        )
        track_temporary_clear_buttons(entry, coordinator, async_add_entities)
        track_zone_clear_buttons(entry, coordinator, async_add_entities)
        # P09.1: the reset of a writable current hot water setpoint.
        track_setpoint_reset_buttons(entry, coordinator, async_add_entities)
        rrc_platforms.track(Platform.BUTTON, entry, coordinator, async_add_entities)
        # R-32: the sign-off of the variable tariff (disabled by default).
        track_control_entities(
            entry,
            coordinator,
            async_add_entities,
            sign_off_descriptions,
            VariableTariffSignOff,
        )
        # R-38: start an offered gateway update (disabled by default).
        track_firmware_controls(entry, coordinator, async_add_entities, Platform.BUTTON)


def build_button_descriptions(
    resources: Mapping[str, Resource],
    context: ControlContext | None = None,
) -> tuple[ButtonEntityDescription, ...]:
    """The regeneration start and, on an RRC controller, the action
    commands of its contracts."""
    descriptions: list[ButtonEntityDescription] = []
    for resource in resources.values():
        assessment = assess_control(resource, context)
        policy = assessment.policy
        if not assessment.eligible or not isinstance(policy, EnumWritePolicy):
            continue
        if policy is SOFTENER_REGENERATION_POLICY:
            descriptions.append(
                ButtonEntityDescription(
                    key=resource.path,
                    translation_key="softener_start_regeneration",
                    entity_registry_enabled_default=False,
                )
            )
        elif policy is WDDW2_RECIRCULATION_START_POLICY:
            # S-16: starts the recirculation where no exact on/off is listed.
            descriptions.append(
                BoschBuderusButtonEntityDescription(
                    key=resource.path,
                    translation_key="wddw2_recirculation_start",
                    entity_registry_enabled_default=True,
                    write_policy=policy,
                )
            )
        elif policy.action and rrc_contracts.owns(policy):
            descriptions.append(
                BoschBuderusButtonEntityDescription(
                    key=resource.path,
                    name=rrc_contracts.name(resource.path, "de"),
                    translation_key=rrc_contracts.entity_key(
                        resource.path, Platform.BUTTON.value
                    ),
                    icon=rrc_contracts.icon(resource.path),
                    entity_registry_enabled_default=policy.enabled_by_default,
                    write_policy=policy,
                )
            )
    return tuple(descriptions)


def _write_policy(description: ButtonEntityDescription) -> EnumWritePolicy:
    if isinstance(description, BoschBuderusButtonEntityDescription):
        return description.write_policy
    return SOFTENER_REGENERATION_POLICY


class BoschBuderusRegenerationButton(
    CoordinatorEntity[BoschBuderusDataUpdateCoordinator], ButtonEntity
):
    """Start once; a lost response is resolved by reading without another PUT."""

    _attr_has_entity_name = True

    def __init__(
        self,
        coordinator: BoschBuderusDataUpdateCoordinator,
        description: ButtonEntityDescription,
    ) -> None:
        super().__init__(coordinator)
        self.entity_description = description
        semantic = description.key.strip("/").replace("/", ":")
        self._attr_unique_id = f"{coordinator.gateway.gateway_id}:{semantic}:start"
        policy = _write_policy(description)
        language = coordinator.hass.config.language
        self._attr_name = grouped_entity_name(
            coordinator,
            description.key,
            (
                rrc_contracts.owns(policy)
                and rrc_contracts.name(description.key, language)
            )
            or (
                localize(language, "Zirkulation starten", "Start recirculation")
                if policy is WDDW2_RECIRCULATION_START_POLICY
                else localize(language, "Regeneration starten", "Start regeneration")
            ),
        )

    @property
    def resource_path(self) -> str:
        """The command path the button reads and writes (O51)."""
        return self.entity_description.key

    @property
    def available(self) -> bool:
        snapshot = (self.coordinator.data or {}).get(self.entity_description.key)
        return (
            super().available
            and snapshot is not None
            and snapshot.available
            and snapshot.freshness is Freshness.FRESH
            and (
                assessment := assess_control(
                    snapshot.resource, context_of(self.coordinator)
                )
            ).eligible
            and assessment.policy is _write_policy(self.entity_description)
            and (
                # S-16: the recirculation starts whatever it reports now.
                assessment.policy is WDDW2_RECIRCULATION_START_POLICY
                or snapshot.resource.value in ("on", "off")
            )
        )

    async def async_press(self) -> None:
        await async_set_control(
            self.coordinator,
            self.entity_description.key,
            "on",
            _write_policy(self.entity_description),
        )

    @property
    def device_info(self) -> DeviceInfo:
        return device_info_for_resource(self.coordinator, self.entity_description.key)
