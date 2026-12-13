"""LAT01: the load of the two local read tracks, as diagnostic sensors.

A K40/MX400 local access reads in two tracks: controller signals one after
the other, other data points alongside (see ``local_budget.ReadTrack``). Per
track three sensors show its load (in % of a minute, see
``local_polling.capacity``), the average gateway time of its recent reads and
its current spacing between two starts (brake included). They are disabled by
default, have no attributes and send no request.

One timer per gateway works the figures out once a minute and writes a
sensor only when its value changed; the updates of the coordinator write
nothing. A change of availability (the local access starts or stops) is
written at once. The sensors are created once a local access of the gateway
runs (or one exists in the entity registry); an iCom local access has none.
At setup without a configured local access (it was removed) their registry
entries are removed, like those of the local-only readings.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Final

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorStateClass,
)
from homeassistant.const import PERCENTAGE, EntityCategory, UnitOfTime
from homeassistant.core import callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.event import async_track_time_interval

from .const import DOMAIN
from .device import device_info_for_resource
from .local_budget import TRACKS, ReadTrack

if TYPE_CHECKING:
    from homeassistant.helpers.device_registry import DeviceInfo
    from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

    from .coordinator import BoschBuderusDataUpdateCoordinator
    from .local_polling.capacity import ReadLoad, TrackLoad
    from .local_selection import LocalSelection
    from .platform_scope import DiscoveryLifecycle

# The figures are worked out and written at most this often.
UPDATE_INTERVAL: Final = timedelta(seconds=60)
LOAD: Final = "load"
RESPONSE_TIME: Final = "response_time"
READ_SPACING: Final = "read_spacing"
KINDS: Final = (LOAD, RESPONSE_TIME, READ_SPACING)
_VALUES: Final[dict[str, Callable[[TrackLoad], int | None]]] = {
    LOAD: lambda load: load.percent,
    RESPONSE_TIME: lambda load: load.response_ms,
    READ_SPACING: lambda load: load.spacing_ms,
}


def translation_key(track: ReadTrack, kind: str) -> str:
    return f"local_{track.value}_{kind}"


def translation_keys() -> tuple[str, ...]:
    return tuple(translation_key(track, kind) for track in TRACKS for kind in KINDS)


def unique_id(coordinator: BoschBuderusDataUpdateCoordinator, key: str) -> str:
    return f"{coordinator.gateway.gateway_id}:{key}"


def _selection(
    coordinator: BoschBuderusDataUpdateCoordinator,
) -> LocalSelection | None:
    return coordinator.local_selection


def _available(selection: LocalSelection | None) -> bool:
    """Whether a K40/MX400 local access of the selection runs."""
    check = getattr(selection, "read_load_available", None)
    return bool(check()) if callable(check) else False


class LocalLoadMonitor:
    """Works the load out once a minute for the added sensors of a gateway."""

    def __init__(self, coordinator: BoschBuderusDataUpdateCoordinator) -> None:
        self._coordinator = coordinator
        self._sensors: list[LocalLoadSensor] = []
        self._load: ReadLoad | None = None
        self._available = False
        self._selection: LocalSelection | None = None
        self._unsubscribe: list[Callable[[], None]] = []
        self._unsubscribe_states: Callable[[], None] | None = None

    @property
    def load(self) -> ReadLoad | None:
        return self._load

    @callback
    def attach(self, sensor: LocalLoadSensor) -> None:
        """A sensor was added: the first one starts the timer."""
        if not self._sensors:
            hass = self._coordinator.hass
            self._unsubscribe = [
                async_track_time_interval(
                    hass, self._tick, UPDATE_INTERVAL, name="local read load"
                ),
                self._coordinator.async_add_listener(self._check_available),
            ]
            self._listen()
            self._evaluate()
        self._sensors.append(sensor)
        sensor.show(self._load, write=False)

    @callback
    def detach(self, sensor: LocalLoadSensor) -> None:
        """A sensor was removed: the last one stops the timer."""
        if sensor in self._sensors:
            self._sensors.remove(sensor)
        if self._sensors:
            return
        for unsubscribe in self._unsubscribe:
            unsubscribe()
        self._unsubscribe = []
        self._stop_listening()

    @callback
    def _evaluate(self) -> None:
        selection = _selection(self._coordinator)
        self._load = selection.read_load() if selection is not None else None
        self._available = self._load is not None

    @callback
    def _show(self) -> None:
        for sensor in tuple(self._sensors):
            sensor.show(self._load)

    @callback
    def _tick(self, _now: datetime | None = None) -> None:
        """Once a minute: work the figures out, write the changed sensors."""
        self._listen()
        self._evaluate()
        self._show()

    @callback
    def _check_available(self) -> None:
        """An update of the coordinator or of a local access: only a change
        of availability is written at once, with fresh figures."""
        self._listen()
        selection = _selection(self._coordinator)
        available = _available(selection)
        if available is self._available:
            return
        self._evaluate()
        self._show()

    @callback
    def _listen(self) -> None:
        """Follow the state changes of the local accesses (a start, a stop),
        which an update of the coordinator alone does not announce."""
        selection = _selection(self._coordinator)
        if selection is self._selection:
            return
        self._stop_listening()
        if selection is not None:
            self._selection = selection
            self._unsubscribe_states = selection.subscribe_states(self._check_available)

    @callback
    def _stop_listening(self) -> None:
        if self._unsubscribe_states is not None:
            self._unsubscribe_states()
        self._unsubscribe_states = None
        self._selection = None


class LocalLoadSensor(SensorEntity):
    """One figure of one read track of the gateway's local access."""

    _attr_has_entity_name = True
    _attr_should_poll = False
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_entity_registry_enabled_default = False
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_suggested_display_precision = 0

    def __init__(
        self,
        coordinator: BoschBuderusDataUpdateCoordinator,
        monitor: LocalLoadMonitor,
        track: ReadTrack,
        kind: str,
    ) -> None:
        self._coordinator = coordinator
        self._monitor = monitor
        self._track = track
        self._kind = kind
        key = translation_key(track, kind)
        self._attr_translation_key = key
        self._attr_unique_id = unique_id(coordinator, key)
        if kind == LOAD:
            self._attr_native_unit_of_measurement = PERCENTAGE
        else:
            self._attr_device_class = SensorDeviceClass.DURATION
            self._attr_native_unit_of_measurement = UnitOfTime.MILLISECONDS
        # What the sensor shows: available, and the value.
        self._shown: tuple[bool, int | None] = (False, None)

    @property
    def device_info(self) -> DeviceInfo:
        return device_info_for_resource(self._coordinator, "/gateway")

    @property
    def available(self) -> bool:
        return self._shown[0]

    @property
    def native_value(self) -> int | None:
        return self._shown[1]

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self._monitor.attach(self)

    async def async_will_remove_from_hass(self) -> None:
        self._monitor.detach(self)
        await super().async_will_remove_from_hass()

    @callback
    def show(self, load: ReadLoad | None, *, write: bool = True) -> None:
        """Show the figure of ``load``; write only when it changed."""
        shown = (
            (True, _VALUES[self._kind](load.track(self._track)))
            if load is not None
            else (False, None)
        )
        if shown == self._shown:
            return
        self._shown = shown
        if write and self.hass is not None:
            self.async_write_ha_state()


def track_local_load_sensors(
    entry: DiscoveryLifecycle,
    coordinator: BoschBuderusDataUpdateCoordinator,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add the six sensors once a K40/MX400 local access of the gateway runs.

    At setup without a configured local access (it was removed) the registry
    entries of the six sensors are removed, so they do not stay unavailable
    for good; while running, a removed access only makes them unavailable (a
    reload cleans up), like the local-only readings."""
    registry = er.async_get(coordinator.hass)
    keys = translation_keys()
    added = False
    selection = _selection(coordinator)
    if (
        selection is not None
        and getattr(coordinator, "read_only_view", False) is not True
        and not selection.has_configured_local_access
    ):
        for key in keys:
            entity_id = registry.async_get_entity_id(
                "sensor", DOMAIN, unique_id(coordinator, key)
            )
            if entity_id is not None:
                registry.async_remove(entity_id)

    def ready() -> bool:
        selection = _selection(coordinator)
        return _available(selection) or any(
            registry.async_get_entity_id("sensor", DOMAIN, unique_id(coordinator, key))
            is not None
            for key in keys
        )

    @callback
    def discover() -> None:
        nonlocal added
        if added or not ready():
            return
        added = True
        monitor = LocalLoadMonitor(coordinator)
        async_add_entities(
            [
                LocalLoadSensor(coordinator, monitor, track, kind)
                for track in TRACKS
                for kind in KINDS
            ]
        )

    discover()
    if not added:
        entry.async_on_unload(coordinator.async_add_listener(discover))
