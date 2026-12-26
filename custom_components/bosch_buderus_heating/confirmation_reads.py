"""I194: the reads and the notice after a change that was not confirmed.

The coordinator keeps the unconfirmed changes (``write_confirmation``).
This part plans the reads of the setting about 5, 15 and 30 seconds after
the change through the urgent reads of a regular cycle (only the setting, so
the requests and the limits of the access stay as they are), ends the wait
when a reading decides or no reading came in time, notes the outcome in the
trace of the change and shows a notice when the change was not taken over.

A frost protection temperature above the reduced temperature of its circuit
gets a hint of its own (an EMS1 controller such as an FW100 may keep frost
at most at the reduced temperature; the gateway reports no such limit, so
nothing is refused for it).
"""

from __future__ import annotations

import logging
import math
import re
from collections.abc import Callable
from functools import partial
from time import monotonic
from typing import TYPE_CHECKING, Final

from homeassistant.components import persistent_notification as pn
from homeassistant.core import CALLBACK_TYPE, HassJob, callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.event import async_call_later

from .const import DOMAIN
from .entity_keys import semantic_key
from .i18n import localize
from .pointt import Resource
from .resource_catalog import resource_name
from .write_confirmation import (
    GIVE_UP_SECONDS,
    LATE_CONFIRMED,
    NOT_READ,
    AwaitingConfirmations,
)
from .writes import EnumWritePolicy, NumberWritePolicy, confirms_value

if TYPE_CHECKING:
    from datetime import datetime

    from .coordinator import BoschBuderusDataUpdateCoordinator

_LOGGER = logging.getLogger(__name__)

# The hint of a frost protection temperature above the reduced temperature.
FROST_ABOVE_REDUCED: Final = "frost_above_reduced"
_FROST_LEVEL: Final = re.compile(r"^(/heatingCircuits/[^/]+/temperatureLevels/)frost$")


def frost_above_reduced(coordinator: object, path: str, value: object) -> bool:
    """Whether ``value`` for the frost protection temperature of a heating
    circuit lies above the last reading of its reduced temperature (``low``)."""
    match = _FROST_LEVEL.fullmatch(path)
    if (
        match is None
        or isinstance(value, bool)
        or not isinstance(value, int | float)
        or not math.isfinite(value)
    ):
        return False
    data = getattr(coordinator, "data", None) or {}
    snapshot = data.get(match[1] + "low")
    resource = getattr(snapshot, "resource", None)
    reduced = resource.value if isinstance(resource, Resource) else None
    return (
        isinstance(reduced, int | float)
        and not isinstance(reduced, bool)
        and math.isfinite(reduced)
        and float(value) > float(reduced)
    )


def notice_id(entry_id: str) -> str:
    """One notice per config entry; a new one replaces the last."""
    return f"{DOMAIN}_write_not_applied_{entry_id}"


class ConfirmationReads:
    """The waits of the unconfirmed changes of one coordinator."""

    def __init__(self, coordinator: BoschBuderusDataUpdateCoordinator) -> None:
        self._coordinator = coordinator
        self.tracker = AwaitingConfirmations()
        self._timers: dict[str, list[CALLBACK_TYPE]] = {}
        # The checks of the changes whose wait ended unchanged: a later
        # regular reading that shows the requested value still confirms
        # them (and removes their notice).
        self._unchanged: dict[str, Callable[[Resource], bool]] = {}
        # The path of the notice shown, if any.
        self._notice_path: str | None = None

    def start(
        self,
        path: str,
        policy: EnumWritePolicy | NumberWritePolicy,
        value: object,
        *,
        notify: bool = True,
    ) -> None:
        """A sent change of ``path`` to ``value`` stayed unconfirmed.

        ``notify``: show a notice when it is not taken over; False for a
        room controller contract, whose own message already says that the
        controller may take it over late (up to an hour, ``rrc_write``)."""

        def shows(resource: Resource) -> bool:
            return resource.has_value and confirms_value(policy, resource.value, value)

        coordinator = self._coordinator
        self._cancel(path)
        self._unchanged.pop(path, None)
        self.tracker.start(
            path,
            shows,
            monotonic(),
            hint=FROST_ABOVE_REDUCED
            if frost_above_reduced(coordinator, path, value)
            else None,
            notify=notify,
        )
        hass = coordinator.hass
        if hass.is_stopping:
            return
        # Planned reads end with Home Assistant (cancel_on_shutdown).
        timers = [
            async_call_later(
                hass,
                delay,
                HassJob(partial(self._due, path, index), cancel_on_shutdown=True),
            )
            for index, delay in enumerate(self.tracker.delays)
        ]
        timers.append(
            async_call_later(
                hass,
                GIVE_UP_SECONDS,
                HassJob(partial(self._give_up, path), cancel_on_shutdown=True),
            )
        )
        self._timers[path] = timers

    @callback
    def _due(self, path: str, index: int, _now: datetime) -> None:
        if not self.tracker.due(path, index):
            return
        self._coordinator.read_confirmation_soon(path)

    def observe(self, resource: Resource) -> None:
        """A regular reading of a path; it may end the wait of its change."""
        path = resource.path
        found = self.tracker.observe(resource)
        if found is None:
            check = self._unchanged.get(path)
            if check is not None and check(resource):
                # Taken over after all, after the last planned read.
                del self._unchanged[path]
                self.tracker.revise_unchanged()
                self._coordinator.write_traces.note_late(path, LATE_CONFIRMED)
                _LOGGER.debug("A change was taken over after its last planned read")
                self._dismiss(path)
            return
        outcome, entry = found
        self._cancel(path)
        self._coordinator.write_traces.note_late(path, outcome)
        if outcome == LATE_CONFIRMED:
            _LOGGER.debug("A change was confirmed late by a later reading")
            self._dismiss(path)
            return
        self._unchanged[path] = entry.check
        if not entry.notify:
            return
        _LOGGER.info(
            "The heating system did not take over a change (%s); the value it "
            "reports applies",
            "frost protection above the reduced temperature"
            if entry.hint == FROST_ABOVE_REDUCED
            else "no confirmation after reading again",
        )
        self._show_notice(path, entry.hint)

    @callback
    def _give_up(self, path: str, _now: datetime) -> None:
        if self.tracker.give_up(path) is None:
            return
        self._cancel(path)
        self._coordinator.write_traces.note_late(path, NOT_READ)
        # The control is shown as unavailable again until a reading comes.
        self._coordinator.async_update_listeners()

    def end(self, path: str) -> None:
        """A later change of ``path`` was confirmed or has a current reading."""
        if self.tracker.end(path):
            self._cancel(path)
        self._unchanged.pop(path, None)
        self._dismiss(path)

    def close(self) -> None:
        """Stop every planned read (the end of the coordinator)."""
        for path in list(self._timers):
            self._cancel(path)

    def _cancel(self, path: str) -> None:
        for unsubscribe in self._timers.pop(path, ()):
            unsubscribe()

    def _show_notice(self, path: str, hint: str | None) -> None:
        coordinator = self._coordinator
        entry = coordinator.config_entry
        if entry is None:
            return
        try:
            language = coordinator.hass.config.language
            name = self._name(path, language)
            if hint == FROST_ABOVE_REDUCED:
                message = localize(
                    language,
                    "Das Gateway hat den Wert bisher nicht übernommen; die "
                    "Frostschutztemperatur darf bei manchen Reglern nicht über "
                    "der Absenktemperatur liegen. Es gilt der Wert, den die "
                    "Heizungsanlage meldet.",
                    "The gateway has not taken over the value so far; on some "
                    "controllers the frost protection temperature must not be "
                    "above the reduced temperature. The value the heating "
                    "system reports applies.",
                )
            else:
                message = localize(
                    language,
                    "Die Heizungsanlage hat die Änderung auch beim erneuten "
                    "Lesen bisher nicht bestätigt. Es gilt der Wert, den sie "
                    "meldet.",
                    "The heating system has not confirmed the change so far, "
                    "also not when it was read again. The value it reports "
                    "applies.",
                )
            title = localize(
                language,
                "{name}: Änderung bisher nicht übernommen",
                "{name}: change not taken over so far",
            )
            pn.async_create(
                coordinator.hass,
                message,
                title.format(name=name),
                notice_id(entry.entry_id),
            )
            self._notice_path = path
        except Exception:
            _LOGGER.debug("The notice of a change not taken over failed", exc_info=True)

    def _name(self, path: str, language: str) -> str:
        """The name the control of ``path`` shows (also one set by the
        user), else the name of the setting."""
        coordinator = self._coordinator
        hass = coordinator.hass
        unique_id = (
            f"{coordinator.gateway.gateway_id}:{semantic_key(path, None)}:control"
        )
        registry = er.async_get(hass)
        for platform in ("number", "select", "switch"):
            entity_id = registry.async_get_entity_id(platform, DOMAIN, unique_id)
            state = None if entity_id is None else hass.states.get(entity_id)
            if state is not None:
                return state.name
        return resource_name(path, language=language)

    def _dismiss(self, path: str) -> None:
        coordinator = self._coordinator
        entry = coordinator.config_entry
        if self._notice_path != path or entry is None:
            return
        self._notice_path = None
        pn.async_dismiss(coordinator.hass, notice_id(entry.entry_id))
