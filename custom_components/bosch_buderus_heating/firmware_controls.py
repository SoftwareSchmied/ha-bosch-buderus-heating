"""Two controls of a cloud gateway's firmware updates (R-36, R-38).

Both are disabled by default and exist only for a gateway whose firmware
update list the cloud answers (``firmware_updates``); the update entity
itself still installs nothing.

- *Automatic firmware updates* (switch, R-36): switches the gateway's
  automatic updates like the menu of the app, through the update service
  (``POST firmwareUpdates/autoConfirmation``), never through
  ``/gateway/update/enabled``. It exists only where the service reports
  the setting as changeable, and switching sends one request and reads the
  list again until it shows the new setting. It never starts an update.
- *Start gateway update* (button, R-38): starts an update the cloud offers
  (``PUT /gateway/update/triggerRequest`` with "true", like the app). It is
  available only while an update is offered (waiting or denied, with a
  version other than the installed one), sends exactly one request per
  press, never repeats it, and reports a refusal. After a press it stays
  unavailable for that version until the next regular read of the list.
  An update interrupts the gateway and the heating system for a while.

Only through the cloud. Expected, untested on a real installation.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from time import monotonic
from typing import Any, Final

from homeassistant.components.button import ButtonEntity, ButtonEntityDescription
from homeassistant.components.switch import SwitchEntity, SwitchEntityDescription
from homeassistant.const import EntityCategory, Platform
from homeassistant.core import callback
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity import Entity
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN
from .control import cloud_down_error, refuse_in_hold, refused_error
from .coordinator import BoschBuderusDataUpdateCoordinator
from .device import device_info_for_resource
from .firmware_updates import (
    READ_INTERVAL,
    FirmwareUpdateTracker,
    firmware_list_offered,
    firmware_update_tracker,
)
from .held_readings import cloud_usable
from .platform_scope import DiscoveryLifecycle
from .pointt import (
    AuthenticationError,
    PointTError,
    ProtocolError,
    RateLimited,
)
from .pointt.exceptions import refusal_from
from .pointt.firmware_updates import OFFERED_STATES, FirmwareUpdates
from .pointt.models import JsonValue

TRIGGER_PATH: Final = "/gateway/update/triggerRequest"
TRIGGER_VALUE: Final = "true"
AUTO_UPDATE_KEY: Final = "firmware_auto_update"
TRIGGER_KEY: Final = "gateway_update_start"
# The reads of the list after switching the automatic updates: after 2, 4
# and 8 seconds (14 s in all), never a second request.
AUTO_UPDATE_READ_BACK_DELAYS: Final = (2.0, 4.0, 8.0)

AUTO_UPDATE_DESCRIPTION: Final = SwitchEntityDescription(
    key=AUTO_UPDATE_KEY,
    translation_key=AUTO_UPDATE_KEY,
    entity_category=EntityCategory.CONFIG,
    entity_registry_enabled_default=False,
)
TRIGGER_DESCRIPTION: Final = ButtonEntityDescription(
    key=TRIGGER_KEY,
    translation_key=TRIGGER_KEY,
    entity_category=EntityCategory.CONFIG,
    entity_registry_enabled_default=False,
)


def auto_update_changeable(updates: FirmwareUpdates | None) -> bool:
    """The service reports the automatic updates, as changeable."""
    return (
        updates is not None
        and updates.auto_update_changeable is True
        and isinstance(updates.auto_update_enabled, bool)
    )


def update_offered(updates: FirmwareUpdates | None) -> str | None:
    """The version of an update that can be started, else None.

    Only a waiting or denied update with a version other than the installed
    one; an update being installed (approved) cannot be started again.
    """
    if (
        updates is None
        or updates.update is None
        or updates.update.state not in OFFERED_STATES
    ):
        return None
    return updates.offered_version


def _unique_id(coordinator: BoschBuderusDataUpdateCoordinator, key: str) -> str:
    return f"{coordinator.gateway.gateway_id}:{key}"


def track_firmware_controls(
    entry: DiscoveryLifecycle,
    coordinator: BoschBuderusDataUpdateCoordinator,
    async_add_entities: AddConfigEntryEntitiesCallback,
    platform: Platform,
) -> None:
    """Add the control of ``platform`` once the list allows it (or at once
    if it exists from before); it keeps the list read while it is shown.
    None for a view whose cloud account lacks the list (OA-ON-1)."""
    if not firmware_list_offered(coordinator):
        return
    tracker = firmware_update_tracker(coordinator)
    entry.async_on_unload(tracker.attach())
    switch = platform is Platform.SWITCH
    key = AUTO_UPDATE_KEY if switch else TRIGGER_KEY

    def create() -> Entity:
        if switch:
            return FirmwareAutoUpdateSwitch(coordinator, tracker)
        return GatewayUpdateButton(coordinator, tracker)

    registered = (
        er.async_get(coordinator.hass).async_get_entity_id(
            platform, DOMAIN, _unique_id(coordinator, key)
        )
        is not None
    )
    if registered:
        async_add_entities([create()])
        return
    added = False

    @callback
    def discover() -> None:
        nonlocal added
        shown = tracker.shown()
        if added or shown is None or (switch and not auto_update_changeable(shown)):
            return
        added = True
        async_add_entities([create()])

    discover()
    if not added:
        entry.async_on_unload(tracker.add_listener(discover))


class _FirmwareControl(CoordinatorEntity[BoschBuderusDataUpdateCoordinator]):
    """Shared parts: the tracker, the gateway device, the cloud checks."""

    _attr_has_entity_name = True

    def __init__(
        self,
        coordinator: BoschBuderusDataUpdateCoordinator,
        tracker: FirmwareUpdateTracker,
        key: str,
    ) -> None:
        super().__init__(coordinator)
        self._tracker = tracker
        self._attr_unique_id = _unique_id(coordinator, key)

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self.async_on_remove(self._tracker.add_listener(self._tracker_updated))

    @callback
    def _tracker_updated(self) -> None:
        self.async_write_ha_state()

    @property
    def device_info(self) -> DeviceInfo:
        return device_info_for_resource(self.coordinator, "/gateway")

    def _check_cloud(self) -> None:
        """Nothing is sent while the cloud cannot be used."""
        refuse_in_hold(self.coordinator)
        if (down := cloud_down_error(self.coordinator)) is not None:
            raise down

    async def _async_sleep(self, delay: float) -> None:
        # The waits of the coordinator (as for the program names).
        await self.coordinator._switch_program_service.sleep(delay)


def _error(key: str) -> HomeAssistantError:
    return HomeAssistantError(translation_domain=DOMAIN, translation_key=key)


def _invalid() -> ServiceValidationError:
    return ServiceValidationError(
        translation_domain=DOMAIN, translation_key="write_validation_failed"
    )


def _sent_failure(err: PointTError) -> HomeAssistantError | None:
    """The error of a request that surely changed nothing, else None (its
    outcome is open: no answer in time, a server error, an unreadable
    answer)."""
    if isinstance(err, RateLimited):
        return _error("write_rate_limited")
    if isinstance(err, AuthenticationError):
        return _error("write_authentication_failed")
    if (refused := refusal_from(err)) is not None:
        return refused_error(refused)
    return None


def _answer_refused(answer: JsonValue, gateway_id: str) -> bool:
    """The answer of the update service names the gateway as not switched."""
    if not isinstance(answer, list):
        return False
    return any(
        isinstance(item, dict)
        and isinstance(item.get("gatewayId"), str)
        and str(item.get("gatewayId")).strip() == gateway_id.strip()
        and item.get("success") is False
        for item in answer
    )


class FirmwareAutoUpdateSwitch(_FirmwareControl, SwitchEntity):
    """The gateway's automatic firmware updates, switched like in the app."""

    entity_description = AUTO_UPDATE_DESCRIPTION

    def __init__(
        self,
        coordinator: BoschBuderusDataUpdateCoordinator,
        tracker: FirmwareUpdateTracker,
    ) -> None:
        super().__init__(coordinator, tracker, AUTO_UPDATE_KEY)
        self._lock = asyncio.Lock()

    @property
    def available(self) -> bool:
        return cloud_usable(self.coordinator) and auto_update_changeable(
            self._tracker.shown()
        )

    @property
    def is_on(self) -> bool | None:
        shown = self._tracker.shown()
        return shown.auto_update_enabled if shown is not None else None

    async def async_turn_on(self, **kwargs: Any) -> None:
        await self._async_switch(True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self._async_switch(False)

    async def _async_switch(self, enabled: bool) -> None:
        async with self._lock:
            shown = self._tracker.shown()
            if not auto_update_changeable(shown):
                raise _invalid()
            assert shown is not None
            if shown.auto_update_enabled is enabled:
                return  # already so: nothing is sent
            self._check_cloud()
            gateway_id = self.coordinator.gateway.gateway_id
            try:
                answer = await self.coordinator.app_client.post_firmware_auto_update(
                    gateway_id, enabled
                )
            except ProtocolError:
                answer = None  # sent, the answer unreadable: reading decides
            except PointTError as err:
                if (failure := _sent_failure(err)) is not None:
                    raise failure from err
                answer = None  # no answer in time: reading decides
            if _answer_refused(answer, gateway_id):
                raise _error("write_refused")
            await self._async_confirm(
                lambda updates: updates.auto_update_enabled is enabled
            )

    async def _async_confirm(self, shows: Callable[[FirmwareUpdates], bool]) -> None:
        """Read the list again until it shows the change; never send again."""
        for delay in AUTO_UPDATE_READ_BACK_DELAYS:
            await self._async_sleep(delay)
            updates = await self._tracker.async_read_after_change()
            if updates is not None and shows(updates):
                return
        raise _error("write_not_confirmed")


class GatewayUpdateButton(_FirmwareControl, ButtonEntity):
    """Start an offered gateway update; one request per press."""

    entity_description = TRIGGER_DESCRIPTION

    def __init__(
        self,
        coordinator: BoschBuderusDataUpdateCoordinator,
        tracker: FirmwareUpdateTracker,
    ) -> None:
        super().__init__(coordinator, tracker, TRIGGER_KEY)
        self._lock = asyncio.Lock()
        # The version a press was sent for and when (monotonic).
        self._sent: tuple[str, float] | None = None

    def _startable(self) -> str | None:
        version = update_offered(self._tracker.shown())
        if version is None:
            return None
        if self._sent is not None and self._sent[0] == version:
            if monotonic() - self._sent[1] < READ_INTERVAL.total_seconds():
                return None  # pressed already; wait for the next regular read
            self._sent = None
        return version

    @property
    def available(self) -> bool:
        return cloud_usable(self.coordinator) and self._startable() is not None

    async def async_press(self) -> None:
        async with self._lock:
            version = self._startable()
            if version is None:
                raise _invalid()
            self._check_cloud()
            try:
                await self.coordinator.client.put_resource_value(
                    self.coordinator.gateway.gateway_id, TRIGGER_PATH, TRIGGER_VALUE
                )
            except ProtocolError:
                pass  # accepted, the answer unreadable
            except PointTError as err:
                if (failure := _sent_failure(err)) is not None:
                    raise failure from err
                # No answer in time: it may have started. Never sent again.
                self._sent = (version, monotonic())
                raise _error("write_not_confirmed") from err
            self._sent = (version, monotonic())
        # The list shows the update being installed once the cloud took it.
        await self._tracker.async_read_after_change()
