"""Persistent Home Assistant fault notifications using the existing fault state."""

from __future__ import annotations

import asyncio
import hashlib
import html
import logging
import re
from collections.abc import Callable, Iterable, Mapping
from datetime import datetime
from typing import TYPE_CHECKING, Any, Protocol

from homeassistant.components import persistent_notification as pn
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from .const import CONF_FAULT_NOTIFICATIONS, CONF_NOTIFY_NOTICES, DOMAIN
from .entry_sources import notification_gateways
from .faults import (
    ActiveFault,
    FaultEventType,
    FaultFamily,
    FaultLifecycleEvent,
    FaultSeverity,
    FaultTracker,
    fault_severity_label,
    fault_summary,
)
from .i18n import language_code, localize, localize_all
from .log_helpers import log_failure

if TYPE_CHECKING:
    from homeassistant.config_entries import ConfigEntry

    from .pointt import Gateway

_LOGGER = logging.getLogger(__name__)
_MAX_DETAILS = 25
_RANK = {FaultSeverity.UNKNOWN: 0, FaultSeverity.FAULT: 1, FaultSeverity.CRITICAL: 2}
# With the option on, warnings and maintenance join the notification. They
# rank below every fault, so a fault after a dismissed warning shows again;
# the stored ranks of faults keep their earlier values.
_NOTICE_RANK = {FaultSeverity.MAINTENANCE: -2, FaultSeverity.WARNING: -1}
_ALL_RANKS = {**_NOTICE_RANK, **_RANK}
_UNSEEN = -3
_TEXT = {
    "en": {
        "title": "{name}: heating system fault",
        "resolved_title": "{name}: faults resolved",
        "changed_title": "{name}: heating system notifications",
        "active": "Active faults: {count}",
        "changed": "Still reported with a changed classification: {count}",
        "resolved_details": "Confirmed resolved: {count}",
        "first_seen": "First detected",
        "resolved_at": "Confirmed resolved",
        "observation_times": "Times observed by Home Assistant ({zone}).",
        "unconfirmed": (
            "Last reported faults. Their current status has not yet been confirmed."
        ),
        "resolved": "The previously reported faults are no longer active.",
        # SYSTEM-07: the same with warnings or maintenance among them.
        "resolved_notices_title": "{name}: notifications cleared",
        "unconfirmed_notices": (
            "Last reported notifications. "
            "Their current status has not yet been confirmed."
        ),
        "resolved_notices": (
            "The previously reported notifications are no longer active."
        ),
        "more_resolved_notices": (
            "{count} older cleared notifications are no longer listed."
        ),
        "more": "{count} additional active faults.",
        "active_notices": "Active notifications: {count}",
        "more_notices": "{count} additional active notifications.",
        "more_changed": "{count} additional notifications with changed classification.",
        "more_resolved": "{count} older resolved faults are no longer listed.",
        "open": "Open heating system",
        "dismiss": (
            "Dismissing this notification does not acknowledge or reset a fault "
            "on the heating system."
        ),
        "system": "Heating system {number}",
        # The texts that name the appliance, for an air conditioner.
        "air_title": "{name}: air conditioner fault",
        "air_changed_title": "{name}: air conditioner notifications",
        "air_open": "Open air conditioner",
        "air_dismiss": (
            "Dismissing this notification does not acknowledge or reset a fault "
            "on the air conditioner."
        ),
        "air_system": "Air conditioner {number}",
    },
    "de": {
        "title": "{name}: Anlagenstörung",
        "resolved_title": "{name}: Störungen behoben",
        "changed_title": "{name}: Anlagenmeldungen",
        "active": "Aktive Störungen: {count}",
        "changed": "Weiterhin gemeldet, mit geänderter Einstufung: {count}",
        "resolved_details": "Bestätigt behoben: {count}",
        "first_seen": "Erstmals erkannt",
        "resolved_at": "Als behoben bestätigt",
        "observation_times": (
            "Zeitpunkte nach Beobachtung durch Home Assistant ({zone})."
        ),
        "unconfirmed": (
            "Zuletzt gemeldete Störungen. "
            "Ihr aktueller Status ist noch nicht bestätigt."
        ),
        "resolved": "Die zuvor gemeldeten Störungen sind nicht mehr aktiv.",
        "resolved_notices_title": "{name}: Meldungen erledigt",
        "unconfirmed_notices": (
            "Zuletzt gemeldete Anlagenmeldungen. "
            "Ihr aktueller Status ist noch nicht bestätigt."
        ),
        "resolved_notices": "Die zuvor gemeldeten Meldungen sind nicht mehr aktiv.",
        "more_resolved_notices": (
            "{count} ältere erledigte Meldungen werden nicht mehr aufgelistet."
        ),
        "more": "{count} weitere aktive Störungen.",
        "active_notices": "Aktive Meldungen: {count}",
        "more_notices": "{count} weitere aktive Meldungen.",
        "more_changed": "{count} weitere Meldungen mit geänderter Einstufung.",
        "more_resolved": (
            "{count} ältere behobene Störungen werden nicht mehr aufgelistet."
        ),
        "open": "Anlage öffnen",
        "dismiss": (
            "Das Entfernen dieser Benachrichtigung quittiert oder setzt keine "
            "Störung an der Anlage zurück."
        ),
        "system": "Anlage {number}",
        "air_title": "{name}: Störung des Klimageräts",
        "air_changed_title": "{name}: Meldungen des Klimageräts",
        "air_open": "Klimagerät öffnen",
        "air_dismiss": (
            "Das Entfernen dieser Benachrichtigung quittiert oder setzt keine "
            "Störung am Klimagerät zurück."
        ),
        "air_system": "Klimagerät {number}",
    },
}
# The texts of an air conditioner in place of those that name the heating system.
_AIR_CONDITIONER_TEXTS = {
    "title": "air_title",
    "changed_title": "air_changed_title",
    "open": "air_open",
    "dismiss": "air_dismiss",
    "system": "air_system",
}


def _texts(language: str, *, air_conditioner: bool = False) -> dict[str, str]:
    texts = localize_all(language, _TEXT["de"], _TEXT["en"])
    if air_conditioner:
        texts.update({key: texts[air] for key, air in _AIR_CONDITIONER_TEXTS.items()})
    return texts


def gateway_notification_key(gateway_id: str) -> str:
    """Use an opaque local key instead of exposing a cloud identifier."""
    return hashlib.sha256(gateway_id.encode()).hexdigest()[:24]


def notification_id(entry_id: str, gateway_id: str) -> str:
    """Keep one notification identity per configured installation."""
    return f"{DOMAIN}_faults_{entry_id}_{gateway_notification_key(gateway_id)}"


def notification_policy(
    options: Mapping[str, Any], gateway_id: str
) -> tuple[bool, int]:
    """Default to enabled; tolerate missing and malformed local options."""
    values = options.get(CONF_FAULT_NOTIFICATIONS)
    value = (
        values.get(gateway_notification_key(gateway_id))
        if isinstance(values, dict)
        else None
    )
    if not isinstance(value, dict):
        return True, 0
    enabled = value.get("enabled")
    reset = value.get("reset", 0)
    return (
        enabled if isinstance(enabled, bool) else True,
        reset
        if isinstance(reset, int) and not isinstance(reset, bool) and reset >= 0
        else 0,
    )


def notification_includes_notices(options: Mapping[str, Any]) -> bool:
    """Warnings and maintenance in the bell notification: off by default."""
    return options.get(CONF_NOTIFY_NOTICES) is True


def notification_store(
    hass: HomeAssistant, entry_id: str, gateway_id: str
) -> Store[dict[str, Any]]:
    """Keep only dismissal fingerprints and local option revision in private storage."""
    return Store(hass, 1, notification_id(entry_id, gateway_id), private=True)


async def async_remove_notification_store(
    hass: HomeAssistant, entry_id: str, gateway_id: str
) -> None:
    """Delete the dismissals of one gateway of a removed entry (STORE-5)."""
    await notification_store(hass, entry_id, gateway_id).async_remove()


def installation_device(
    hass: HomeAssistant, entry_id: str, gateway_id: str
) -> dr.DeviceEntry | None:
    """Find the device within this entry, also on older supported HA versions."""
    return next(
        (
            device
            for device in dr.async_entries_for_config_entry(
                dr.async_get(hass), entry_id
            )
            if (DOMAIN, gateway_id) in device.identifiers
        ),
        None,
    )


def installation_name(
    hass: HomeAssistant,
    entry_id: str,
    gateway_id: str,
    number: int = 1,
    *,
    air_conditioner: bool = False,
) -> str:
    """Prefer the user's device name, without falling back to a cloud identifier."""
    device = installation_device(hass, entry_id, gateway_id)
    if device and (name := device.name_by_user or device.name):
        return name
    texts = _texts(hass.config.language, air_conditioner=air_conditioner)
    return texts["system"].format(number=number)


def _incident_key(fault: ActiveFault) -> str:
    # first_seen_at survives restarts but changes after a confirmed recurrence.
    return hashlib.sha256(
        f"{fault.fingerprint}|{fault.first_seen_at.isoformat()}".encode()
    ).hexdigest()


def _has_notices(faults: Iterable[ActiveFault]) -> bool:
    """Whether a warning or a maintenance message is among these entries."""
    return any(fault.severity in _NOTICE_RANK for fault in faults)


def _safe_text(value: str) -> str:
    """Render bounded manufacturer text as text rather than Markdown or HTML."""
    value = " ".join(value.split())[:240]
    # X82: quotes stay as they are; an apostrophe as an HTML entity would
    # get its "#" escaped below and show as "&#x27;" in the notification.
    return re.sub(
        r"([\\\x60*_{}\[\]()!#|>])", r"\\\1", html.escape(value, quote=False)
    )


class FaultSource(Protocol):
    """A source of one gateway's faults: a heating system or an air
    conditioner, each with its fault tracking."""

    @property
    def faults(self) -> FaultTracker: ...

    @property
    def gateway(self) -> Gateway: ...


class FaultNotifications:
    """Display confirmed changes without modifying cloud faults or their events."""

    def __init__(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry[Any],
        coordinator: FaultSource | None,
        *,
        source_current: Callable[[], bool] = lambda: True,
        gateway_id: str | None = None,
        tracker: FaultTracker | None = None,
        flush_tracker: bool = True,
    ) -> None:
        self.hass = hass
        self.entry = entry
        self.coordinator: FaultSource | None = coordinator
        self._source_current = source_current
        if coordinator is None and (gateway_id is None or tracker is None):
            raise ValueError(
                "Offline notifications require a known gateway and baseline"
            )
        resolved_tracker = coordinator.faults if coordinator is not None else tracker
        assert resolved_tracker is not None
        self._tracker: FaultTracker = resolved_tracker
        self._retained_faults = self._tracker.active
        self._includes_notices = notification_includes_notices(entry.options)
        resolved_gateway = (
            coordinator.gateway.gateway_id if coordinator is not None else gateway_id
        )
        assert resolved_gateway is not None
        self._gateway_id: str = resolved_gateway
        self._flush_tracker = flush_tracker
        self._id = notification_id(entry.entry_id, self._gateway_id)
        self._store = notification_store(hass, entry.entry_id, self._gateway_id)
        self._dismissed: dict[str, int] = {}
        self._reset = 0
        self._visible = False
        self._last_content: tuple[str, str] | None = None
        self._reported: dict[str, ActiveFault] = {}
        # SYSTEM-07: whether the visible notification has listed a warning or
        # a maintenance message; then its texts speak of notifications.
        self._reported_notices = False
        if coordinator is None:
            self._reported = {
                _incident_key(fault): fault
                for fault in self._shown(self._tracker.active)
            }
            self._reported_notices = _has_notices(self._reported.values())
        self._resolved: dict[str, FaultLifecycleEvent] = {}
        self._omitted_resolved = 0
        self._remove_callbacks: list[Callable[[], None]] = []
        self._remove_tracker_callbacks: list[Callable[[], None]] = []
        self._closed = False
        self._dirty = False
        self._save_schedule_failed = False
        self._update_error_logged = False

    async def async_start(self) -> None:
        """Restore suppression before inspecting already active faults."""
        if self._closed or self._remove_callbacks:
            return
        try:
            stored = await self._store.async_load()
        except Exception as err:
            log_failure(
                _LOGGER,
                logging.WARNING,
                "Stored fault notification preferences could not be read",
                error=err,
            )
            stored = None
        if self._closed or self._remove_callbacks:
            return
        if isinstance(stored, dict):
            reset = stored.get("reset")
            if isinstance(reset, int) and not isinstance(reset, bool) and reset >= 0:
                self._reset = reset
            dismissed = stored.get("dismissed")
            if isinstance(dismissed, dict):
                self._dismissed = {
                    key: rank
                    for key, rank in dismissed.items()
                    if isinstance(key, str)
                    and re.fullmatch(r"[0-9a-f]{64}", key)
                    and isinstance(rank, int)
                    and not isinstance(rank, bool)
                    and rank in _ALL_RANKS.values()
                }
        self._remove_callbacks = [
            pn.async_register_callback(self.hass, self._notification_changed),
        ]
        if self._source_current():
            self._attach_tracker()
        self.async_update()

    def _attach_tracker(self) -> None:
        self._remove_tracker_callbacks = [
            self._tracker.async_add_state_listener(self.async_update),
            self._tracker.async_add_event_observer(self._fault_changed),
        ]

    @callback
    def detach_source(self) -> None:
        """Retain visible incidents as unconfirmed while their access is absent."""
        for remove in self._remove_tracker_callbacks:
            remove()
        self._remove_tracker_callbacks.clear()
        self.coordinator = None
        self._source_current = lambda: False
        self.async_update()

    @callback
    def replace_source(
        self,
        coordinator: FaultSource,
        current: Callable[[], bool],
    ) -> None:
        if self._closed or coordinator.gateway.gateway_id != self._gateway_id:
            raise ValueError("Notification source identity changed")
        self.detach_source()
        self.coordinator = coordinator
        self._tracker = coordinator.faults
        self._source_current = current
        if self._remove_callbacks:
            self._attach_tracker()
        self.async_update()

    @property
    def _ranks(self) -> Mapping[FaultSeverity, int]:
        """The severities the notification shows, with their ranks."""
        return _ALL_RANKS if self._includes_notices else _RANK

    def _shown(self, faults: tuple[ActiveFault, ...]) -> tuple[ActiveFault, ...]:
        ranks = self._ranks
        return tuple(fault for fault in faults if fault.severity in ranks)

    @property
    def _confirmed(self) -> bool:
        return self._source_current() and self._tracker.current_state_confirmed

    @property
    def _active_faults(self) -> tuple[ActiveFault, ...]:
        current = self._shown(
            self._tracker.active if self._source_current() else self._retained_faults
        )
        if self._confirmed:
            return current
        retained = {
            key: fault
            for key, fault in self._reported.items()
            if fault.severity in self._ranks
        }
        retained.update({_incident_key(fault): fault for fault in current})
        return tuple(retained.values())

    @callback
    def async_update(self) -> None:
        """Apply one complete fault snapshot; never let UI errors break polling."""
        if self._closed:
            return
        try:
            if self._source_current():
                self._retained_faults = self._tracker.active
            self._update()
        except Exception as err:
            if not self._update_error_logged:
                log_failure(
                    _LOGGER,
                    logging.ERROR,
                    "The heating fault notification could not be updated",
                    error=err,
                )
                self._update_error_logged = True
        else:
            self._update_error_logged = False

    def _update(self) -> None:
        if self._save_schedule_failed:
            self._schedule_save()
        enabled, reset = notification_policy(self.entry.options, self._gateway_id)
        if reset != self._reset:
            self._reset = reset
            self._dismissed.clear()
            self._schedule_save()
        includes_notices = notification_includes_notices(self.entry.options)
        if includes_notices != self._includes_notices:
            # Another set of severities: the notification starts over, like
            # one enabled again; dismissals stay.
            self._includes_notices = includes_notices
            if self._visible:
                self._remove_notification()
        ranks = self._ranks
        active = self._active_faults
        current = {_incident_key(fault): ranks[fault.severity] for fault in active}
        # Only discard obsolete suppression after the tracker has confirmed absence.
        # A retained fault remains in "current" during partial/failed reads.
        if active or self._confirmed:
            # SYSTEM-13: every incident still reported keeps its dismissal,
            # also one the notification does not show right now (a warning
            # while the option is off).
            known = set(current) | {
                _incident_key(fault)
                for fault in (
                    self._tracker.active
                    if self._source_current()
                    else self._retained_faults
                )
            }
            retained = {
                key: rank for key, rank in self._dismissed.items() if key in known
            }
            if retained != self._dismissed:
                self._dismissed = retained
                self._schedule_save()
        if not enabled:
            self._remove_notification()
            return
        # Keep the current classification of previously shown faults. A change
        # to warning or maintenance alone does not confirm their resolution.
        for fault in self._tracker.active if self._source_current() else ():
            key = _incident_key(fault)
            if key in self._reported:
                self._reported[key] = fault
        if active:
            if not self._visible and not any(
                rank > self._dismissed.get(key, _UNSEEN)
                for key, rank in current.items()
            ):
                return
            if not self._visible:
                self._clear_details()
            self._reported.update({_incident_key(fault): fault for fault in active})
            self._reported_notices |= _has_notices(active)
            self._show(*self._content(active))
        elif self._visible and (self._reported or self._confirmed):
            self._show(*self._content(()))

    @callback
    def _fault_changed(self, event: FaultLifecycleEvent) -> None:
        """Retain only confirmed resolutions belonging to the visible notification."""
        if (
            self._closed
            or not self._source_current()
            or not self._visible
            or event.event_type is not FaultEventType.RESOLVED
        ):
            return
        key = _incident_key(event.fault)
        if self._reported.pop(key, None) is None:
            return
        self._resolved[key] = event
        if len(self._resolved) > _MAX_DETAILS:
            oldest = min(
                self._resolved,
                key=lambda item: (self._resolved[item].observed_at, item),
            )
            del self._resolved[oldest]
            self._omitted_resolved += 1

    def _time(self, value: datetime, language: str) -> str:
        """Show HA observation times with the configured zone's actual UTC offset."""
        local = dt_util.as_local(value)
        # The usual date order of the language; a data file can set its own.
        date_format = localize(language, "%d.%m.%Y", "%Y-%m-%d")
        return local.strftime(f"{date_format} %H:%M:%S %z")

    def _detail(
        self, fault: ActiveFault, language: str, resolved_at: datetime | None = None
    ) -> str:
        texts = _texts(language)
        details = [
            fault_severity_label(fault.severity, language),
            fault.code or "",
            fault.subcode or "",
            fault_summary(fault, language),
        ]
        line = "- " + ": ".join(_safe_text(part) for part in details if part)
        line += (
            f"  \n  {texts['first_seen']}: {self._time(fault.first_seen_at, language)}"
        )
        if resolved_at is not None:
            line += f"  \n  {texts['resolved_at']}: {self._time(resolved_at, language)}"
        return line

    def _air_conditioner(self, active: tuple[ActiveFault, ...]) -> bool:
        """Whether the notification shows the faults of an air conditioner, also
        saved ones before the unit is read again after a restart."""
        faults = (
            *active,
            *self._reported.values(),
            *(event.fault for event in self._resolved.values()),
        )
        return any(fault.family is FaultFamily.AIR_CONDITIONER for fault in faults)

    def _content(self, active: tuple[ActiveFault, ...]) -> tuple[str, str]:
        language = language_code(self.hass.config.language)
        air_conditioner = self._air_conditioner(active)
        texts = _texts(language, air_conditioner=air_conditioner)
        try:
            gateways = notification_gateways(self.entry)
        except ValueError:
            gateways = (self._gateway_id,)
        number = (
            gateways.index(self._gateway_id) + 1 if self._gateway_id in gateways else 1
        )
        name = installation_name(
            self.hass,
            self.entry.entry_id,
            self._gateway_id,
            number,
            air_conditioner=air_conditioner,
        )
        names = [
            installation_name(self.hass, self.entry.entry_id, gateway, index)
            for index, gateway in enumerate(gateways, 1)
            if isinstance(gateway, str)
        ]
        if names.count(name) > 1:
            name = f"{name} ({number})"
        name = " ".join(name.split())[:240]
        ranks = self._ranks
        changed = tuple(
            fault for fault in self._reported.values() if fault.severity not in ranks
        )
        # Warnings and maintenance (option on) count as notifications.
        faults_only = all(fault.severity in _RANK for fault in active)
        # SYSTEM-07: the texts about the reported entries follow what the
        # notification has listed.
        reported = "_notices" if self._reported_notices else ""
        if active:
            title = texts["title" if faults_only else "changed_title"].format(name=name)
            lines = [
                texts["active" if faults_only else "active_notices"].format(
                    count=len(active)
                )
            ]
            if not self._confirmed:
                unconfirmed = "unconfirmed" if faults_only else "unconfirmed_notices"
                lines += ["", texts[unconfirmed]]
            ordered = sorted(
                active,
                key=lambda fault: (
                    -ranks[fault.severity],
                    fault.code or "",
                    fault.fingerprint,
                ),
            )
            for fault in ordered[:_MAX_DETAILS]:
                lines.append(self._detail(fault, language))
            if len(active) > _MAX_DETAILS:
                more = texts["more" if faults_only else "more_notices"]
                lines += ["", more.format(count=len(active) - _MAX_DETAILS)]
        elif changed:
            title = texts["changed_title"].format(name=name)
            lines = []
            if not self._confirmed:
                lines.append(texts[f"unconfirmed{reported}"])
        elif reported:
            title = texts["resolved_notices_title"].format(name=name)
            lines = [texts["resolved_notices"]]
        else:
            title = texts["resolved_title"].format(name=name)
            lines = [texts["resolved"]]
        if changed:
            lines += ["", texts["changed"].format(count=len(changed))]
            for fault in sorted(changed, key=_incident_key)[:_MAX_DETAILS]:
                lines.append(self._detail(fault, language))
            if len(changed) > _MAX_DETAILS:
                lines += [
                    "",
                    texts["more_changed"].format(count=len(changed) - _MAX_DETAILS),
                ]
        if self._resolved:
            lines += [
                "",
                texts["resolved_details"].format(
                    count=len(self._resolved) + self._omitted_resolved
                ),
            ]
            for event in sorted(
                self._resolved.values(),
                key=lambda item: (item.observed_at, _incident_key(item.fault)),
                reverse=True,
            ):
                lines.append(self._detail(event.fault, language, event.observed_at))
            if self._omitted_resolved:
                lines += [
                    "",
                    texts[f"more_resolved{reported}"].format(
                        count=self._omitted_resolved
                    ),
                ]
        lines += [
            "",
            texts["observation_times"].format(zone=self.hass.config.time_zone),
        ]
        if active or changed:
            lines += ["", texts["dismiss"]]
        device = installation_device(self.hass, self.entry.entry_id, self._gateway_id)
        if device:
            lines += ["", f"[{texts['open']}](/config/devices/device/{device.id})"]
        return title, "\n".join(lines)

    def _show(self, title: str, message: str) -> None:
        content = (title, message)
        if self._visible and self._last_content == content:
            return
        pn.async_create(self.hass, message, title, self._id)
        self._visible = True
        self._last_content = content

    @callback
    def _notification_changed(
        self, update_type: pn.UpdateType, notifications: dict[str, pn.Notification]
    ) -> None:
        if (
            self._closed
            or update_type is not pn.UpdateType.REMOVED
            or self._id not in notifications
        ):
            return
        if self._visible:
            # SYSTEM-13: added to the earlier dismissals; those of incidents
            # that are no longer reported are dropped by the next update.
            self._dismissed.update(
                {
                    _incident_key(fault): self._ranks[fault.severity]
                    for fault in self._active_faults
                }
            )
            self._schedule_save()
        self._visible = False
        self._last_content = None
        self._clear_details()

    def _clear_details(self) -> None:
        self._reported.clear()
        self._reported_notices = False
        self._resolved.clear()
        self._omitted_resolved = 0

    def _remove_notification(self) -> None:
        # Our own cleanup is not a user dismissal.
        self._visible = False
        self._last_content = None
        self._clear_details()
        pn.async_dismiss(self.hass, self._id)

    def _schedule_save(self) -> None:
        self._dirty = True
        try:
            self._store.async_delay_save(self._serialize, 1)
        except Exception as err:
            if not self._save_schedule_failed:
                log_failure(
                    _LOGGER,
                    logging.WARNING,
                    "Fault notification preferences could not be queued",
                    error=err,
                )
            self._save_schedule_failed = True
        else:
            self._save_schedule_failed = False

    def _serialize(self) -> dict[str, Any]:
        return {"dismissed": dict(self._dismissed), "reset": self._reset}

    async def async_close(self) -> None:
        """Flush a just-dismissed notification before an integration reload."""
        self.stop()
        try:
            if self._flush_tracker:
                await self._tracker.async_flush()
        except Exception as err:
            log_failure(
                _LOGGER,
                logging.WARNING,
                "The fault baseline could not be saved during unload",
                error=err,
            )
        if self._dirty:
            try:
                await self._store.async_save(self._serialize())
            except Exception as err:
                log_failure(
                    _LOGGER,
                    logging.WARNING,
                    "Fault notification preferences could not be saved",
                    error=err,
                )

    @callback
    def stop(self) -> None:
        """Disconnect observers and remove the locally owned notification."""
        self._closed = True
        for remove in (*self._remove_callbacks, *self._remove_tracker_callbacks):
            remove()
        self._remove_callbacks.clear()
        self._remove_tracker_callbacks.clear()
        try:
            self._remove_notification()
        except Exception as err:
            log_failure(
                _LOGGER,
                logging.WARNING,
                "The heating fault notification could not be removed",
                error=err,
            )


async def async_setup_notifications(
    hass: HomeAssistant, entry: ConfigEntry[Any]
) -> tuple[FaultNotifications, ...]:
    """Keep notification setup failures independent of heating entities."""
    managers: list[FaultNotifications] = []
    for coordinator in entry.runtime_data.coordinators:
        manager = FaultNotifications(hass, entry, coordinator)
        try:
            await manager.async_start()
        except asyncio.CancelledError:
            manager.stop()
            for started in managers:
                started.stop()
            raise
        except Exception as err:
            manager.stop()
            log_failure(
                _LOGGER,
                logging.ERROR,
                "Heating fault notifications could not be initialized",
                error=err,
            )
        else:
            managers.append(manager)
            entry.async_on_unload(manager.stop)
    return tuple(managers)


async def async_update_notification_options(
    hass: HomeAssistant, entry: ConfigEntry[Any]
) -> None:
    """Apply options locally, without reloading or waking the cloud coordinator."""
    for manager in entry.runtime_data.notifications:
        manager.async_update()
