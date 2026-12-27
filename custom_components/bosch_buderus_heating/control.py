"""Shared Home Assistant control helpers."""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping
from datetime import datetime
from typing import Any, Final

from homeassistant.core import callback
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.entity import Entity, EntityDescription
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.util import dt as dt_util

from .confirmation_reads import frost_above_reduced
from .const import DOMAIN
from .coordinator import BoschBuderusDataUpdateCoordinator, Freshness
from .hybrid_controls import UPDATE_REQUIRED_KEY, HybridGatewayUpdateRequired
from .icom_write import LocalWriteUnavailable
from .platform_scope import DiscoveryLifecycle
from .pointt import (
    AuthenticationError,
    PointTError,
    RateLimited,
    Resource,
    WriteNotConfirmed,
    WriteRefused,
    WriteValidationError,
)
from .rrc_contract_base import RRC_ID
from .rrc_write import RrcWritePending
from .tbso_control import async_write_switching_off
from .variable_tariff import TARIFF_ACTIVE_KEY, TariffOptimisationActive
from .write_service import AccessWrites, translated
from .writes import (
    ContractRejected,
    ControlContext,
    ControlLocked,
    ControlUnused,
    EnumWritePolicy,
    NumberWritePolicy,
    RrcWriteNotConfirmed,
    WriteBusy,
    WriteNotSent,
    context_of,
)


class HeldCapabilities(Entity):
    """O30: keep the last known capabilities while no current reading exists.

    Unavailable, before the first reading after a reload or during a source
    switch, an entity reports the capabilities (options, state class, limits,
    modes) it reported last; a new entity those of its registry entry. A
    reload or a source switch then no longer removes and restores them for a
    moment, and Home Assistant's registry is not updated twice each time.
    Place the class first among the bases.
    """

    _held_capabilities: Mapping[str, Any] | None = None
    _held_from_registry = False

    def _capabilities_current(self) -> bool:
        """Whether the capabilities come from a current reading."""
        return self.available

    def _live_capabilities(self) -> Mapping[str, Any] | None:
        return super().capability_attributes

    @property
    def capability_attributes(self) -> Any:  # the platform's own type
        live = self._live_capabilities()
        if self._capabilities_current():
            self._held_capabilities = live
            self._held_from_registry = True  # a current value replaces it
            return live
        if not self._held_from_registry:
            self._held_from_registry = True
            self._held_capabilities = self._registered_capabilities()
        held = self._held_capabilities
        return held if held is not None else live

    def _registered_capabilities(self) -> Mapping[str, Any] | None:
        """Capabilities the registry entry kept from the last state write."""
        entry = self.registry_entry
        if entry is None and self.hass is not None and self.unique_id is not None:
            platform = getattr(self, "platform", None)
            domain = getattr(platform, "domain", None)
            if domain is None:
                return None
            registry = er.async_get(self.hass)
            entity_id = registry.async_get_entity_id(domain, DOMAIN, self.unique_id)
            entry = registry.async_get(entity_id) if entity_id is not None else None
        return entry.capabilities if entry is not None else None


def track_control_entities[DescriptionT: EntityDescription](
    entry: DiscoveryLifecycle,
    coordinator: BoschBuderusDataUpdateCoordinator,
    async_add_entities: AddConfigEntryEntitiesCallback,
    build: Callable[[Mapping[str, Resource], ControlContext], tuple[DescriptionT, ...]],
    create: Callable[[BoschBuderusDataUpdateCoordinator, DescriptionT], Entity],
) -> None:
    """Add newly eligible resources once and retain registry/user decisions.

    ``build`` gets the current resources and the coordinator's write
    context (S11). Plan 3.10: a new control comes only when a configured
    access of the plant can change it (``AccessWrites``; the app's
    coordinators write every path); a control already registered is always
    created, locked with its reason. A skipped one is checked again only
    once the accesses write other paths (``writes_fingerprint``).
    """
    seen: set[str] = set()
    # RV-OA-6 K3: skipped keys -> the accesses' writes they were skipped for.
    skipped: dict[str, object] = {}
    checked: list[Mapping[str, Resource]] = []
    contexts: list[ControlContext] = []
    accesses = coordinator if isinstance(coordinator, AccessWrites) else None

    @callback
    def discover() -> None:
        resources = {
            path: item.resource
            for path, item in (coordinator.data or {}).items()
            if item.available and item.freshness is Freshness.FRESH
        }
        # Started with the stored inventory (P47): the control exists at once
        # and stays unavailable until a fresh reading confirms it.
        for path, resource in coordinator.stored_resources().items():
            resources.setdefault(path, resource)
        context = context_of(coordinator)
        if unchanged_input(checked, resources) and contexts == [context]:
            return
        contexts[:] = [context]
        entities = []
        writes = None if accesses is None else accesses.writes_fingerprint()
        new = [
            item
            for item in build(resources, context)
            if item.key not in seen
            and skipped.get(item.key, _NOT_SKIPPED) is not writes
        ]
        writable: set[str] | None = None
        if new and accesses is not None:
            writable = {
                item.key
                for item in build(accesses.access_resources(resources), context)
            }
        registered: set[str] | None = None
        for description in new:
            entity = create(coordinator, description)
            if writable is not None and description.key not in writable:
                if registered is None:
                    registered = _registered(coordinator)
                if entity.unique_id not in registered:
                    skipped[description.key] = writes
                    continue
            skipped.pop(description.key, None)
            seen.add(description.key)
            entities.append(entity)
        if entities:
            async_add_entities(entities)

    entry.async_on_unload(coordinator.async_add_listener(discover))
    discover()


# The mark of a key not skipped (``None`` is the writes of no access).
_NOT_SKIPPED: Final = object()


def _registered(coordinator: BoschBuderusDataUpdateCoordinator) -> set[str]:
    """The unique IDs registered for the config entry of a coordinator."""
    entry = coordinator.config_entry
    if entry is None:
        return set()
    return {
        item.unique_id
        for item in er.async_entries_for_config_entry(
            er.async_get(coordinator.hass), entry.entry_id
        )
    }


def unchanged_input(
    checked: list[Mapping[str, Resource]], resources: Mapping[str, Resource]
) -> bool:
    """O1: whether a discovery callback saw exactly these resources last time.

    The descriptions depend on nothing but the resources, so equal input
    gives equal descriptions. Equal objects compare by identity first; only
    replaced resources compare their content. Otherwise ``checked`` keeps
    the new input for the next call.
    """
    if checked and checked[0] == resources:
        return True
    checked[:] = [resources]
    return False


def track_rrc_entities[DescriptionT: EntityDescription](
    entry: DiscoveryLifecycle,
    coordinator: BoschBuderusDataUpdateCoordinator,
    async_add_entities: AddConfigEntryEntitiesCallback,
    build: Callable[[Mapping[str, Resource], ControlContext], tuple[DescriptionT, ...]],
    create: Callable[[BoschBuderusDataUpdateCoordinator, DescriptionT], Entity],
) -> None:
    """``track_control_entities`` for the RRC packages (W1 to W6).

    ``build`` runs only once the coordinator recognised an RRC controller
    (S11); each description key is added once. Entities stay when the
    evidence goes away for a moment.
    """

    def rrc_only(
        resources: Mapping[str, Resource], context: ControlContext
    ) -> tuple[DescriptionT, ...]:
        return build(resources, context) if context.rrc_plant else ()

    track_control_entities(entry, coordinator, async_add_entities, rrc_only, create)


def track_entity_once(
    entry: DiscoveryLifecycle,
    coordinator: BoschBuderusDataUpdateCoordinator,
    async_add_entities: AddConfigEntryEntitiesCallback,
    ready: Callable[[], bool],
    create: Callable[[], Entity],
) -> None:
    """Add one entity as soon as its resources exist, also when found later."""
    added = False

    @callback
    def discover() -> None:
        nonlocal added
        if added or not ready():
            return
        added = True
        async_add_entities([create()])

    discover()
    if not added:
        entry.async_on_unload(coordinator.async_add_listener(discover))


# S8: the text of a locked setting names what is locked; the first match wins.
_LOCKED_KEYS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(rf"/zones/zn{RRC_ID}/userMode"), "rrc_mode_locked"),
    (re.compile(r"/zones/.+"), "rrc_zone_setting_locked"),
    (re.compile(r"/heatingCircuits/hc[0-9]+/boost.*"), "rrc_boost_locked"),
    (re.compile(r"/heatingCircuits/.+"), "rrc_circuit_setting_locked"),
    (re.compile(r"/dhwCircuits/.+"), "rrc_dhw_setting_locked"),
    (re.compile(r"/devices/.+"), "rrc_device_setting_locked"),
)


def locked_translation_key(path: str) -> str:
    """The message of a setting the controller currently locks (S8)."""
    return next(
        (key for pattern, key in _LOCKED_KEYS if pattern.fullmatch(path)),
        "rrc_setting_locked",
    )


# The text of a setting the controller offers but does not use now (``used``
# false); the first match wins.
_UNUSED_KEYS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"/system/awayMode/enabled"), "rrc_away_unused"),
    (
        re.compile(rf"(?:/zones/zn{RRC_ID}|/system)/openWindowDetection/.+"),
        "rrc_window_detection_unused",
    ),
    (re.compile(r"/dhwCircuits/.+"), "rrc_dhw_setting_unused"),
    (re.compile(r"/devices/.+"), "rrc_device_setting_unused"),
)


def unused_translation_key(path: str) -> str:
    """The message of a setting the controller does not use now."""
    return next(
        (key for pattern, key in _UNUSED_KEYS if pattern.fullmatch(path)),
        "rrc_setting_unused",
    )


# Why the cloud cannot take a command now, as the message of the command.
_CLOUD_DOWN_KEYS = {
    "auth_required": "command_cloud_auth_required",
    "cloud_stopped": "command_cloud_stopped",
    "rate_limited": "command_cloud_rate_limited",
    "protection_pause": "command_cloud_protection_pause",
    "cloud_unreachable": "command_cloud_unreachable",
}


def pause_end_text(until: datetime | None) -> str:
    """Local end of a pause; with the date when it is not today."""
    if until is None:
        return ""
    local = dt_util.as_local(until)
    if local.date() == dt_util.now().date():
        return local.strftime("%H:%M")
    return local.strftime("%Y-%m-%d %H:%M")


def cloud_down_error(coordinator: object) -> HomeAssistantError | None:
    """The message for a command while the cloud cannot be used, else None.

    A paused, limited, stopped or unreachable cloud, or one that needs a new
    sign-in, rejects every command; saying so is more useful than a message
    about the command itself. Nothing has been sent at this point.
    """
    status = getattr(coordinator, "control_status", None)
    if not callable(status):
        return None
    reason, until = status()
    key = _CLOUD_DOWN_KEYS.get(reason or "")
    if key is None:
        return None
    if getattr(coordinator, "without_cloud", False) is True:
        # P16b: a system without a cloud account; the reason concerns its
        # local access (paused, waiting for new passwords, no answer).
        return HomeAssistantError(
            translation_domain=DOMAIN,
            translation_key=LocalWriteUnavailable.translation_key,
        )
    return HomeAssistantError(
        translation_domain=DOMAIN,
        translation_key=key,
        translation_placeholders={"until": pause_end_text(until)},
    )


def refused_key(err: WriteRefused) -> str:
    """P03.3: the translation key of a refused write, for a service message
    and for a dialog error alike; with HTTP 412 it names the missing
    precondition."""
    return "write_refused_precondition" if err.precondition else "write_refused"


def refused_error(err: WriteRefused) -> HomeAssistantError:
    """P03.3: the message of a write the cloud refused with a client error;
    with HTTP 412 it names the missing precondition."""
    return HomeAssistantError(
        translation_domain=DOMAIN, translation_key=refused_key(err)
    )


def refuse_in_hold(coordinator: object) -> None:
    """A change during the hold over a short cloud blip is refused with the
    usual "cloud not reachable" (``cloud_hold``).

    The entities of a held blip are shown as available, so Home Assistant passes
    their service calls on; nothing may be sent for them. The change would read
    the setting again first, but a cloud that answers that read is no reason to
    write after a failed refresh. The structured writes of the room controllers
    and every control written through ``async_set_control`` call this.
    """
    holding = getattr(coordinator, "cloud_holding", None)
    local = getattr(coordinator, "writes_locally", None)
    if callable(local) and local():
        return  # P16.2: the local way does not wait for the cloud
    if callable(holding) and holding():
        raise cloud_down_error(coordinator) or HomeAssistantError(
            translation_domain=DOMAIN, translation_key="write_failed"
        )


def failed_locally(coordinator: object) -> bool:
    """P16c: whether the last change ended on the local way (its message
    then names no cloud problem)."""
    way = getattr(coordinator, "last_write_route", None)
    if way in ("local", "cloud"):
        return bool(way == "local")
    local = getattr(coordinator, "writes_locally", None)
    return callable(local) and bool(local())


async def async_set_control(
    coordinator: BoschBuderusDataUpdateCoordinator,
    path: str,
    value: str | float,
    policy: EnumWritePolicy | NumberWritePolicy,
    *,
    expected: tuple[Resource, ...] = (),
    fresh: tuple[Resource, ...] = (),
) -> None:
    """Write a control and expose only translated, value-free HA errors.

    ``expected`` and ``fresh``: see ``async_write_control``. R-30: a new
    operating mode of a heating circuit switches the tariff optimisation of
    an iCom gateway off first (``tbso_control``).
    """
    refuse_in_hold(coordinator)

    async def write() -> object:
        if fresh:
            return await coordinator.async_write_control(
                path, value, policy, expected=expected, fresh=fresh
            )
        if expected:
            return await coordinator.async_write_control(
                path, value, policy, expected=expected
            )
        return await coordinator.async_write_control(path, value, policy)

    try:
        # Plan 3.12: the refusals of an access with a quota first.
        await translated(
            coordinator, path, async_write_switching_off(coordinator, path, write)
        )
    except ControlUnused as err:
        raise ServiceValidationError(
            translation_domain=DOMAIN,
            translation_key=unused_translation_key(path)
            if err.contract
            else "control_unused",
        ) from err
    except ControlLocked as err:
        raise ServiceValidationError(
            translation_domain=DOMAIN, translation_key=locked_translation_key(path)
        ) from err
    except (ContractRejected, RrcWritePending) as err:
        # A contract's own refusal; its token is the translation key.
        raise ServiceValidationError(
            translation_domain=DOMAIN, translation_key=err.translation_key
        ) from err
    except HybridGatewayUpdateRequired as err:
        raise ServiceValidationError(
            translation_domain=DOMAIN, translation_key=UPDATE_REQUIRED_KEY
        ) from err
    except TariffOptimisationActive as err:
        raise ServiceValidationError(
            translation_domain=DOMAIN, translation_key=TARIFF_ACTIVE_KEY
        ) from err
    except LocalWriteUnavailable as err:
        # P16.2: the chosen local way cannot be used now; nothing was sent.
        raise HomeAssistantError(
            translation_domain=DOMAIN, translation_key=err.translation_key
        ) from err
    except WriteValidationError as err:
        # P16.2/P16c: a refusal on the local way is no matter of the cloud.
        if (
            not failed_locally(coordinator)
            and (down := cloud_down_error(coordinator)) is not None
        ):
            raise down from err
        raise ServiceValidationError(
            translation_domain=DOMAIN, translation_key="write_validation_failed"
        ) from err
    except RrcWriteNotConfirmed as err:
        # S7: sent to an RRC controller, which may still apply it.
        raise HomeAssistantError(
            translation_domain=DOMAIN, translation_key=err.translation_key
        ) from err
    except WriteNotConfirmed as err:
        raise HomeAssistantError(
            translation_domain=DOMAIN,
            # I194: a frost protection temperature above the reduced one.
            translation_key="write_not_confirmed_frost_above_reduced"
            if frost_above_reduced(coordinator, path, value)
            else "write_not_confirmed",
        ) from err
    except WriteRefused as err:
        raise refused_error(err) from err
    except WriteBusy as err:
        raise HomeAssistantError(
            translation_domain=DOMAIN, translation_key="write_busy"
        ) from err
    except WriteNotSent as err:
        # X72: the request never left (no connection, the sign-in failed
        # first); nothing changed, and the value shown stays current.
        raise HomeAssistantError(
            translation_domain=DOMAIN, translation_key="write_not_sent"
        ) from err
    except AuthenticationError as err:
        raise HomeAssistantError(
            translation_domain=DOMAIN, translation_key="write_authentication_failed"
        ) from err
    except RateLimited as err:
        raise HomeAssistantError(
            translation_domain=DOMAIN, translation_key="write_rate_limited"
        ) from err
    except PointTError as err:
        raise HomeAssistantError(
            translation_domain=DOMAIN, translation_key="write_failed"
        ) from err
