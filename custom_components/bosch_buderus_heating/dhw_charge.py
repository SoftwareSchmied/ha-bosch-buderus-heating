"""Hot water charges of the heat pump, worked out from its readings (X20.2).

One monitor per gateway follows the readings on every update of the
coordinator: a charge runs while the heat source runs and delivers to the
hot water side (``derived_activity``: the 3-way valve, the refrigerant
circuit status or the compressor status). A defrost during a charge neither
ends nor starts it; the charge counts it. A charge counts from the first
reading that shows it to the first one that no longer does, so its duration
is good to about one polling interval. The 3-way valve stays on hot water for
a moment after the hot water stage of a defrost (up to about a minute after
the refrigerant circuit has left the defrost): a charge that starts with the
first reading after a defrost and shows for no longer than ``DEFROST_TAIL`` is
that stage, not a charge, and gives no event. A charge already running when Home
Assistant starts (also when a defrost interrupts it or Home Assistant starts
during a defrost), or one whose readings were missing for longer than
``GAP``, is not counted: its start is unknown.

Its energy comes from the hot water counters of the heat pump, read anyway
(no extra request): the gateway's collection ``/heatSources/emon/
dhwConsumption``, on a hybrid system the heat pump's own collection under
its heat source. They count hot water only, so the monitor waits ``SETTLE``
after the end for a reading taken after it (at most ``MAX_SETTLE``) without
adding other energy. Heat and electricity (compressor plus heater) are the
change of the counters between start and end, the defrost dip of the heat
counter netted, and the COP of the charge is their ratio (``performance.
ratio``). Without the counters at the start or the end, with counters that
moved implausibly, or with a burner share and no counters of the heat pump,
energy and COP are unknown and the event names the reason. Charges are
counted only while Home Assistant runs.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any, Final
from weakref import WeakKeyDictionary, ref

from homeassistant.components.event import EventEntity
from homeassistant.core import CALLBACK_TYPE, callback
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util

from .burner_share import BURNER_SHARE, burner_share
from .const import DOMAIN
from .derived_activity import (
    COMPRESSOR_STATUS,
    DHW_VALVE,
    DHW_VALVE_RELAY,
    HOT_WATER,
    REFRIGERANT_STATUS,
    defrost_paths,
    defrost_state,
    heat_side,
    heat_source_input_paths,
    heat_source_running,
)
from .derived_inputs import Trace, known_paths, number, read
from .device import device_info_for_resource, grouped_entity_name
from .discovery_partial import PLANT_MODEL, names_waiting, waits_for_names
from .i18n import localize
from .performance import (
    COLLECTIONS,
    heat_pump_counter_possible,
    heat_pump_lifetime,
    heat_pump_mode_path,
    lifetime,
    ratio,
    unknown_reason,
)
from .plant_inputs import plant_result_open
from .update_gate import follow_clock

if TYPE_CHECKING:
    from homeassistant.helpers.device_registry import DeviceInfo
    from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

    from .coordinator import BoschBuderusDataUpdateCoordinator
    from .platform_scope import DiscoveryLifecycle

_LOGGER = logging.getLogger(__name__)
EVENT_TYPE: Final = "dhw_charge_finished"
EVENT_KEY: Final = "calculated_dhw_charge"
# The longest gap of the readings that a charge may span.
GAP: Final = timedelta(minutes=15)
# The valve's hot water time after a defrost's hot water stage (observed 21 to
# 28 s, up to a minute) plus a reading: a charge right after a defrost seen
# for no longer is that stage (see the module's description).
DEFROST_TAIL: Final = timedelta(minutes=2)
# How long after the end the counters may take to show the last energy.
SETTLE: Final = timedelta(minutes=10)
MAX_SETTLE: Final = timedelta(minutes=30)
# Far more than one charge takes or uses: a counter change beyond these is an
# outlier (for example a collection read as 0), not the charge.
MAX_HEAT_KWH: Final = 40.0
MAX_ELECTRICITY_KWH: Final = 20.0
# The rounding of the counters: a change down to this is no decrease.
_TOLERANCE_KWH: Final = 0.01
DHW_COLLECTION: Final = COLLECTIONS["dhw"]
TEMPERATURE: Final = "/dhwCircuits/dhw1/actualTemp"
# The entity's device and the reading it belongs to.
ANCHOR: Final = TEMPERATURE
_DHW_CIRCUIT: Final = re.compile(r"/dhwCircuits/dhw\d+/.+")
# Why the energy of a charge is unknown.
COUNTERS_MISSING: Final = "counters_missing"
COUNTERS_IMPLAUSIBLE: Final = "counters_implausible"
_MONITORS: WeakKeyDictionary[object, DhwChargeMonitor] = WeakKeyDictionary()


def unique_id(gateway_id: str) -> str:
    return f"{gateway_id}:dhwCircuits:{EVENT_KEY}"


@dataclass(frozen=True, slots=True)
class Counters:
    """The hot water counters of the heat pump at one moment."""

    heat: float
    electricity: float
    path: str
    observed_at: datetime | None


def dhw_counters(
    coordinator: BoschBuderusDataUpdateCoordinator, trace: Trace
) -> Counters | str:
    """The heat pump's hot water counters now, or why there are none."""
    if burner_share(coordinator, DHW_COLLECTION):
        found = heat_pump_lifetime(coordinator, "dhw")
        if found is None:
            return BURNER_SHARE
        reading, path = found
    else:
        counted = lifetime(coordinator, "dhw")
        if counted is None:
            return COUNTERS_MISSING
        reading, path = counted, DHW_COLLECTION
    trace.used[path] = reading.origin
    return Counters(reading.heat, reading.electricity, path, reading.observed_at)


def input_paths(coordinator: BoschBuderusDataUpdateCoordinator) -> tuple[str, ...]:
    """Every reading the charge entity combines (entity use)."""
    heat_pump = heat_pump_mode_path(coordinator, "dhw")
    return tuple(
        dict.fromkeys(
            (
                *heat_source_input_paths(coordinator),
                *known_paths(coordinator, REFRIGERANT_STATUS),
                COMPRESSOR_STATUS,
                DHW_COLLECTION,
                *((heat_pump,) if heat_pump is not None else ()),
                TEMPERATURE,
            )
        )
    )


def charge_capable(coordinator: BoschBuderusDataUpdateCoordinator) -> bool:
    """A plant whose heat pump charges hot water in a way the readings show:
    a hot water circuit, a reading of the side the heat pump delivers to (the
    3-way valve, the refrigerant circuit or the compressor status) and the
    hot water counters of a heat pump (the gateway's without a burner share,
    or the heat pump's own)."""
    if not known_paths(coordinator, _DHW_CIRCUIT):
        return False
    side = (
        known_paths(coordinator, re.compile(re.escape(DHW_VALVE)))
        or known_paths(coordinator, re.compile(re.escape(DHW_VALVE_RELAY)))
        or known_paths(coordinator, re.compile(re.escape(COMPRESSOR_STATUS)))
        or known_paths(coordinator, REFRIGERANT_STATUS)
    )
    if not side:
        return False
    if heat_pump_counter_possible(coordinator, "dhw"):
        return True
    resources = getattr(coordinator, "resources", None) or {}
    return DHW_COLLECTION in resources and not burner_share(coordinator, DHW_COLLECTION)


@dataclass(slots=True)
class _Charge:
    """One charge while it runs and until its counters have settled."""

    started_at: datetime
    last_seen: datetime
    start: Counters | str
    trace: Trace = field(default_factory=Trace)
    temperature_start: float | None = None
    temperature_end: float | None = None
    defrosts: int = 0
    defrosting: bool = False
    # Started with the first reading after a defrost (``DEFROST_TAIL``).
    after_defrost: bool = False
    ended_at: datetime | None = None
    # The last counters read while the charge settles.
    end: Counters | None = None


class DhwChargeMonitor:
    """The hot water charges of one gateway."""

    def __init__(self, coordinator: BoschBuderusDataUpdateCoordinator) -> None:
        # Weak: the monitor never keeps a coordinator alive (_MONITORS).
        self._coordinator_ref = ref(coordinator)
        self._event_listeners: list[Callable[[dict[str, Any]], None]] = []
        self._unsubscribe: CALLBACK_TYPE | None = None
        self._users = 0
        self._current: _Charge | None = None
        self._last_known: bool | None = None
        self._last_known_at: datetime | None = None
        # The last known reading was one of a defrost.
        self._after_defrost = False
        self.last: dict[str, Any] | None = None

    @property
    def _coordinator(self) -> BoschBuderusDataUpdateCoordinator:
        coordinator = self._coordinator_ref()
        if coordinator is None:
            raise RuntimeError("The coordinator of the charge monitor is gone")
        return coordinator

    @property
    def running(self) -> bool:
        return self._current is not None and self._current.ended_at is None

    def subscribe(self, entry: DiscoveryLifecycle) -> None:
        """Follow the coordinator's updates while ``entry`` uses the monitor."""
        if self._unsubscribe is None:
            listener = self._coordinator.async_add_listener(self.update)
            # X120: its time windows also end after a cycle without news.
            clock = follow_clock(self._coordinator, self.update)

            def unsubscribe() -> None:
                listener()
                clock()

            self._unsubscribe = unsubscribe
        self._users += 1

        def release() -> None:
            self._users -= 1
            if self._users == 0 and self._unsubscribe is not None:
                unsubscribe, self._unsubscribe = self._unsubscribe, None
                unsubscribe()

        entry.async_on_unload(release)

    def add_event_listener(
        self, listener: Callable[[dict[str, Any]], None]
    ) -> Callable[[], None]:
        self._event_listeners.append(listener)
        return lambda: self._event_listeners.remove(listener)

    def _state(self, trace: Trace) -> tuple[bool | None, bool]:
        """Whether a charge runs (``None``: not known now) and whether the
        heat pump defrosts."""
        coordinator = self._coordinator
        defrost = defrost_state(coordinator)
        if defrost is not None and defrost.active:
            return None, True
        running = heat_source_running(coordinator, trace)
        if running is None:
            return None, False
        if not running:
            return False, False
        side = heat_side(coordinator, trace)
        if side is None:
            return None, False
        return side == HOT_WATER, False

    @callback
    def update(self, now: datetime | None = None) -> None:
        """Take the current readings; called on every coordinator update."""
        now = now or dt_util.utcnow()
        trace = Trace()
        charging, defrosting = self._state(trace)
        current = self._current
        if current is not None and current.ended_at is None:
            if now - current.last_seen > GAP:
                # Readings missing too long (an outage): the end is unknown.
                _LOGGER.debug("Charge readings missing too long; charge dropped")
                self._current = current = None
            elif defrosting:
                if not current.defrosting:
                    current.defrosts += 1
                current.defrosting = True
                current.last_seen = now
            elif charging is True:
                current.defrosting = False
                current.last_seen = now
                current.trace.used.update(trace.used)
            elif (
                charging is False
                and current.after_defrost
                and current.last_seen - current.started_at <= DEFROST_TAIL
            ):
                # The valve's time on hot water after a defrost: no charge.
                _LOGGER.debug("Hot water stage of a defrost; no charge")
                self._current = current = None
            elif charging is False:
                current.defrosting = False
                current.ended_at = now
                current.trace.used.update(trace.used)
                current.temperature_end = self._temperature(current.trace)
        if (
            current is not None
            and current.ended_at is not None
            and (charging is True or self._settled(current, now))
        ):
            # A new charge finishes the settling one first.
            self._finish(current)
        if (
            self._current is None
            and charging is True
            and self._last_known is False
            and self._last_known_at is not None
            and now - self._last_known_at <= GAP
        ):
            self._start(now, trace)
        if defrosting:
            # A defrost neither ends nor starts a charge: the state before it
            # stays (X139). A charge that ran with an unknown start before the
            # defrost (Home Assistant started during it) does not start at the
            # defrost's end, nor does one after a defrost Home Assistant
            # started in (unknown before). The state stays current through the
            # defrost only while it was current before it.
            if self._last_known_at is not None and now - self._last_known_at <= GAP:
                self._last_known_at = now
            self._after_defrost = True
        elif charging is not None:
            self._last_known, self._last_known_at = charging, now
            self._after_defrost = False

    def _temperature(self, trace: Trace) -> float | None:
        return number(trace.note(read(self._coordinator, TEMPERATURE)))

    def _start(self, now: datetime, trace: Trace) -> None:
        current = _Charge(now, now, COUNTERS_MISSING, trace)
        current.start = dhw_counters(self._coordinator, current.trace)
        current.temperature_start = self._temperature(current.trace)
        current.after_defrost = self._after_defrost
        self._current = current

    def _settled(self, current: _Charge, now: datetime) -> bool:
        ended = current.ended_at
        assert ended is not None
        counters = dhw_counters(self._coordinator, Trace())
        if isinstance(counters, Counters):
            current.end = counters
        waited = now - ended
        if waited >= MAX_SETTLE:
            return True
        if waited < SETTLE:
            return False
        found = current.end
        return found is None or (
            found.observed_at is not None and found.observed_at > ended
        )

    def _finish(self, current: _Charge) -> None:
        self._current = None
        ended = current.ended_at or current.started_at
        end = dhw_counters(self._coordinator, current.trace)
        if isinstance(end, str) and current.end is not None:
            # The counters are gone now (an outage after the end): the last
            # ones read while the charge settled.
            end = current.end
        heat: float | None = None
        electricity: float | None = None
        cop: float | None = None
        reason: str | None = None
        start = current.start
        if isinstance(start, str):
            reason = start
        elif isinstance(end, str):
            reason = end
        elif end.path != start.path:
            reason = COUNTERS_MISSING
        else:
            heat_change = end.heat - start.heat
            electricity_change = end.electricity - start.electricity
            if not (
                -_TOLERANCE_KWH <= heat_change <= MAX_HEAT_KWH
                and -_TOLERANCE_KWH <= electricity_change <= MAX_ELECTRICITY_KWH
            ):
                reason = COUNTERS_IMPLAUSIBLE
            else:
                heat = round(max(0.0, heat_change), 2)
                electricity = round(max(0.0, electricity_change), 2)
                cop = ratio(heat, electricity)
                if cop is None:
                    reason = unknown_reason(electricity)
        attributes: dict[str, Any] = {
            "started_at": current.started_at.isoformat(),
            "ended_at": ended.isoformat(),
            "duration_min": round((ended - current.started_at).total_seconds() / 60, 1),
            "heat_kwh": heat,
            "electricity_kwh": electricity,
            "cop": cop,
            "defrosts": current.defrosts,
            "temperature_start_c": current.temperature_start,
            "temperature_end_c": current.temperature_end,
            "derived_from": current.trace.attribute(),
        }
        if reason is not None:
            attributes["reason"] = reason
        self.last = attributes
        for listener in tuple(self._event_listeners):
            listener(attributes)


def charge_monitor(
    coordinator: BoschBuderusDataUpdateCoordinator, entry: DiscoveryLifecycle
) -> DhwChargeMonitor:
    """The gateway's monitor, following its coordinator for ``entry``."""
    monitor = _MONITORS.get(coordinator)
    if monitor is None:
        monitor = _MONITORS[coordinator] = DhwChargeMonitor(coordinator)
    monitor.subscribe(entry)
    return monitor


def _registered(coordinator: BoschBuderusDataUpdateCoordinator) -> bool:
    """The charge entity of this entry exists from an earlier start."""
    registry = er.async_get(coordinator.hass)
    config_entry = getattr(coordinator, "config_entry", None)
    entity_id = registry.async_get_entity_id(
        "event", DOMAIN, unique_id(coordinator.gateway.gateway_id)
    )
    entry = registry.async_get(entity_id) if entity_id is not None else None
    return (
        entry is not None
        and config_entry is not None
        and entry.config_entry_id == config_entry.entry_id
    )


def track_dhw_charge_event(
    entry: DiscoveryLifecycle,
    coordinator: BoschBuderusDataUpdateCoordinator,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add the charge event once the plant shows hot water charges."""
    added = False
    # DEV-NAME: whether the heat pump's hot water counters exist follows the
    # plant model's result (a hybrid system counts the boiler in the
    # gateway's collection); an entity registered before stays.
    waiting: set[str] = set()

    @callback
    def discover() -> None:
        nonlocal added
        if added:
            return
        registered = _registered(coordinator)
        if waits_for_names(DHW_COLLECTION, waiting) and not registered:
            return
        if not charge_capable(coordinator) and not registered:
            return
        added = True
        monitor = charge_monitor(coordinator, entry)
        monitor.update()
        async_add_entities([DhwChargeEvent(coordinator, monitor)])

    def release() -> None:
        waiting.clear()
        discover()

    if plant_result_open(entry, coordinator, release):
        waiting.update(names_waiting((PLANT_MODEL,)))
    discover()
    if not added:
        entry.async_on_unload(coordinator.async_add_listener(discover))


class DhwChargeEvent(EventEntity):
    """One event per finished hot water charge, with its energy and COP."""

    _attr_has_entity_name = True
    _attr_should_poll = False
    _attr_translation_key = EVENT_KEY
    _unrecorded_attributes = frozenset({"derived_from"})
    resource_path = ANCHOR

    def __init__(
        self, coordinator: BoschBuderusDataUpdateCoordinator, monitor: DhwChargeMonitor
    ) -> None:
        self.coordinator = coordinator
        self._monitor = monitor
        self._attr_event_types = [EVENT_TYPE]
        self._attr_unique_id = unique_id(coordinator.gateway.gateway_id)
        self._attr_name = grouped_entity_name(
            coordinator,
            ANCHOR,
            localize(
                coordinator.hass.config.language,
                "Ladung (berechnet)",
                "Charge (calculated)",
            ),
        )
        self.extra_resource_paths = (
            *input_paths(coordinator),
            *defrost_paths(coordinator),
        )

    @property
    def device_info(self) -> DeviceInfo:
        return device_info_for_resource(self.coordinator, ANCHOR)

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self.async_on_remove(self._monitor.add_event_listener(self._finished))

    @callback
    def _finished(self, attributes: dict[str, Any]) -> None:
        self._trigger_event(EVENT_TYPE, attributes)
        if self.hass is not None:
            self.async_write_ha_state()
