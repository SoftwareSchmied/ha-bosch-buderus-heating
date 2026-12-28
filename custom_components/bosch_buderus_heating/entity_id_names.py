"""Entity IDs that follow the current names, once per config entry (X114).

Home Assistant makes the entity ID of a new entity from its name and keeps
it afterwards. Many names changed in 0.9.3 (translations, the form "Heating
circuit 1 \N{EN DASH} Boost", the gateway's heat of a hybrid system named
after the boiler ...). An installation from before therefore kept entity IDs
of names that no longer exist, while a new installation gets the entity IDs
of the current names.

Once per config entry, at the first start with this version, every entity
whose entity ID is still exactly the one Home Assistant gave to its name of
then moves to the entity ID Home Assistant gives to its current name, with
the same parts in front (the device name and, where Home Assistant put it
there, the area). An entity ID set in Home Assistant stays. The registry
entry stays the same, so settings, history and statistics go with it. A
repair notice lists every change (old \N{RIGHTWARDS ARROW} new), another one
every entity ID that stays because the one of the current name is taken.
With more than ``PAGE`` changes a notice comes in numbered parts (X129).

Taken is also an entity ID with a history or statistics of its own in the
recorder (an entity that had it before and was removed): Home Assistant
does not merge two histories, it would keep the history of the entity under
its old entity ID and continue the other one (X129). The recorder is asked
once per entity ID before the move; an entity ID the round itself moved away
in this run counts as free (the recorder moves its history in its own
queue), and without a recorder, or when it cannot answer, nothing is taken.

How it works: before any entity of the entry is added, the names Home
Assistant made the entity IDs of are noted in a private file per entry
(``object_id_base`` and ``original_name`` of each registry entry, the device
and area names in front); the file is also the marker of the round. When an
entity is registered again with another name, its entity ID moves once the
entity is fully added (or right away when it is disabled), and only to a
free entity ID. An entity added again with its name of before leaves the
list. The list ends after 30 days at the latest; an entity that does not
come back by then keeps its entity ID.

The cloud readings that got a name of their own after 0.9.3 (X123, the gap
list of ``resource_catalog.GAP_READINGS``) keep the entity ID of their
unnamed reading (N15): at every start they leave the list, also when the
round of 0.9.3 is still running, so their new name never moves them. The
same holds for the iCom readings named in 0.9.4 (P98,
``resource_catalog.ICOM_NAMED_READINGS``) and for the readings named after
0.9.4 (``NAMED_AFTER_094``), with the binary sensor of the tariff
optimisation, for the cloud readings of a K30/K40 heat pump named in
0.9.5 (G1, ``resource_catalog.CLOUD_NAMED_READINGS``), for the
local-only readings named after 0.9.4 (``local_only.named_after_094``), for
the cloud readings of the same documented paths named otherwise in 0.9.3 or
0.9.4 in the language of Home Assistant (``local_only.named_spec``), for
the selection of the operation mode of the auxiliary heater, (I194) for
the sensors and number controls of the temperature levels of a heating
circuit on an EMS1 or CAN bus and (I201) for the two brine temperatures,
whose names were swapped: their entity IDs swap once, only where both are
as Home Assistant gave them (``brine_entity_ids``).
"""

from __future__ import annotations

import asyncio
import logging
import re
from collections.abc import Callable, Iterable, Mapping
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta
from typing import Any, Final

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import ATTR_RESTORED
from homeassistant.core import Event, HomeAssistant, callback
from homeassistant.helpers import area_registry as ar
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import floor_registry as fr
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.event import (
    async_track_state_change_event,
    async_track_time_interval,
)
from homeassistant.helpers.recorder import DATA_INSTANCE
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from .brine_entity_ids import BRINE_KEY
from .const import DOMAIN
from .given_entity_ids import given_entity_id, given_number
from .legacy_bus_controls import HC_LEVEL_NAMES
from .local_only import cloud_named_alike_before, named_after_094, named_spec
from .log_helpers import log_failure
from .resource_catalog import CLOUD_NAMED_READINGS, GAP_READINGS, ICOM_NAMED_READINGS

_LOGGER = logging.getLogger(__name__)

STORAGE_VERSION: Final = 1
STORAGE_PREFIX: Final = f"{DOMAIN}.entity_id_names."
# The round of 0.9.3: the entity IDs of the names of 0.9.3.
ROUND: Final = "b8_entity_ids"
WINDOW: Final = timedelta(days=30)
SWEEP: Final = timedelta(hours=1)
RENAMED_ISSUE: Final = "entity_ids_renamed"
KEPT_ISSUE: Final = "entity_ids_kept"
# X129: at most this many changes per notice; more come in numbered parts.
PAGE: Final = 50
# Entity IDs per question to the recorder.
_ASK_CHUNK: Final = 200
_NAME_FIELDS: Final = frozenset({"object_id_base", "original_name"})
# The parts Home Assistant puts in front of the name, as in
# ``given_entity_ids``; "user_device" is the device name set in Home
# Assistant, "device" the one of the integration.
_DEVICE_AND_NAME: Final[tuple[str | None, ...]] = ("device", None)
_AREA_DEVICE_AND_NAME: Final[tuple[str | None, ...]] = ("area", "device", None)
_ARROW: Final = " \N{RIGHTWARDS ARROW} "
# What became of a noted entity in one run.
_WAIT: Final = "wait"
_DONE: Final = "done"
_MOVED: Final = "moved"
_MOVED_WAITING: Final = "moved_waiting"

Word = tuple[str | None, str | None]

# N15: the unique IDs of the sensors of the readings named after 0.9.3
# (X123): "<gateway>:<path with colons>", for a paired reading also with
# its local and cloud sensors (":source_<source>").
# The readings named after 0.9.4: the system sensors and the gateway
# readings of an iCom system, the tariff number of the tariff optimisation
# (its switch is a binary sensor, see below) and the readings of the heating
# curve and the room influence of a circuit.
NAMED_AFTER_094: Final = (
    "/system/sensors/temperatures/chimney",
    "/system/sensors/temperatures/return",
    "/system/sensors/temperatures/supply_t1",
    "/system/sensors/temperatures/supply_t1_setpoint",
    "/application/tbso/electricity/tariffID",
    "/heatingCircuits/*/heatCurveMin",
    "/heatingCircuits/*/heatCurveMax",
    "/heatingCircuits/*/roomInfluence",
    "/gateway/instAccess",
    "/gateway/instWriteAccess",
    "/gateway/logging/userAcceptance",
    # G3: the readings of a room controller named after 0.9.4 (generic
    # sensors of numbers, or of "true"/"false", before).
    "/gateway/eco/factor1",
    "/gateway/eco/factor2",
    "/gateway/eco/item1",
    "/gateway/eco/item2",
    "/gateway/ui/eco",
    "/gateway/ui/splashScreen",
    "/gateway/displayType",
    "/gateway/housingType",
    "/gateway/operatingMode",
    "/gateway/region",
    "/gateway/localisation",
    "/gateway/versionFirmwareBuild",
    "/gateway/zigbee/versionFirmware",
    "/gateway/time/clockType",
    "/gateway/time/connected",
    "/gateway/time/startup",
    "/gateway/time/startupWifi",
    "/system/interfaces/ems/enabled",
    "/heatingCircuits/*/type",
    "/heatingCircuits/*/typeRoomControl",
    "/zones/*/heatingType",
    "/dhwCircuits/*/state",
    "/devices/*/etrv/temperatureGradient",
    "/devices/*/protocol",
    # B2 (FX7): the counters of a heat pump's own collections of heating and
    # hot water, named with the number of the heat source after 0.9.4 (the
    # same names as the gateway's counters before, one of them with "_2").
    "/heatSources/hs*/emon/chConsumption/*",
    "/heatSources/hs*/emon/dhwConsumption/*",
    # The tap water temperature and flow of a hot water circuit, named after
    # 0.9.5 ("Output temperature" and "Volume flow" before).
    "/dhwCircuits/*/outTemp",
    "/dhwCircuits/*/volumeFlow",
    # The hot water programs of a CAN system, named with their program after
    # 0.9.5 (only the program, such as "A", before).
    "/dhwCircuits/*/dhwTimePrograms/*",
    # I194: the temperature levels of a heating circuit on an EMS1 or CAN bus,
    # named after 0.9.6-beta.1 ("High", "Low", "Frost", "Day" ... before).
    *(f"/heatingCircuits/*/temperatureLevels/{level}" for level in HC_LEVEL_NAMES),
    # TB-1 (I201): named as the apps after 0.9.6-beta.1 ("Passive cooling
    # inlet temperature", "Total system runtime", "Summer/winter mode"
    # before); only the name changes, the entity ID stays.
    "/heatSources/passiveCooling/inflowTemp",
    "/heatSources/workingTime/totalSystem",
    "/heatingCircuits/*/currentSuWiMode",
)
_NAMED_READINGS: Final = re.compile(
    r"^.+?:(?:"
    + "|".join(
        re.escape(template.strip("/").replace("/", ":")).replace(r"\*", "[^:]+")
        for template in (
            *(
                reading.template
                for reading in (
                    *GAP_READINGS,
                    *ICOM_NAMED_READINGS,
                    *CLOUD_NAMED_READINGS,
                )
            ),
            *NAMED_AFTER_094,
        )
    )
    + r")(?::source_[^:]+)?$"
)
# I201: the brine temperatures (cloud, local-only, each source of a pair).
_BRINE_READINGS: Final = re.compile(r"^.+?:(?:" + BRINE_KEY.pattern + r")$")
# The binary sensor of the tariff optimisation, renamed after 0.9.4.
_NAMED_BINARY_SENSORS: Final = re.compile(r"^.+?:application:tbso:enable$")
# The selection of the operation mode of the auxiliary heater, named after
# 0.9.4 like its reading ("Auxiliary heater operation mode", "Auxiliary
# heater" before).
_NAMED_SELECTS: Final = re.compile(
    r"^.+?:heatSources:additionalHeater:operationMode:control$"
)
# I194: the number controls of the temperature levels of a heating circuit on
# an EMS1 or CAN bus, named after 0.9.6-beta.1 like their readings.
_NAMED_NUMBERS: Final = re.compile(
    r"^.+?:heatingCircuits:[^:]+:temperatureLevels:(?:"
    + "|".join(HC_LEVEL_NAMES)
    + r"):control$"
)
# A cloud sensor: "<gateway>:<path with colons>", for a paired reading also
# with its local and cloud sensors (":source_<source>").
_CLOUD_SENSOR: Final = re.compile(r"^.+?:(?P<path>[^:].*?)(?::source_[^:]+)?$")


def _named_reading(item: er.RegistryEntry | None, language: object = None) -> bool:
    """A sensor of a reading named after 0.9.3 (X123), which keeps its
    entity ID (N15); ``language``: the one of Home Assistant, for a reading
    renamed in some languages only."""
    if item is None:
        return False
    if item.domain == "binary_sensor":
        return _NAMED_BINARY_SENSORS.fullmatch(item.unique_id) is not None
    if item.domain == "select":
        return _NAMED_SELECTS.fullmatch(item.unique_id) is not None
    if item.domain == "number":
        return _NAMED_NUMBERS.fullmatch(item.unique_id) is not None
    return item.domain == "sensor" and (
        _NAMED_READINGS.fullmatch(item.unique_id) is not None
        or _BRINE_READINGS.fullmatch(item.unique_id) is not None
        or _local_only_named(item.unique_id)
        or _cloud_named_spec(item.unique_id, language)
    )


# G2: the unique ID of a local-only sensor after the gateway.
_LOCAL_ONLY: Final = ":local_only:"


def _cloud_named_spec(unique_id: str, language: object) -> bool:
    """N15: a cloud sensor of a documented reading the local access names
    (G2), named alike after 0.9.4 ("Mixer Position" before); not the ones the
    cloud named alike before in this language, which follow their names as
    every reading."""
    if (
        _LOCAL_ONLY in unique_id
        or (found := _CLOUD_SENSOR.fullmatch(unique_id)) is None
    ):
        return False
    spec = named_spec("/" + found["path"].replace(":", "/"))
    return spec is not None and not cloud_named_alike_before(spec.key, language)


def _local_only_named(unique_id: str) -> bool:
    """G2 (N15): a local-only sensor named after 0.9.4 (the signals of further
    circuits and heat pumps, the named signals and documented readings)."""
    _, found, rest = unique_id.partition(_LOCAL_ONLY)
    return bool(found and rest) and named_after_094("/" + rest.replace(":", "/"))


@dataclass(slots=True)
class Noted:
    """A registry entry whose entity ID Home Assistant gave to its name.

    ``id``: the registry entry; ``entity_id``, ``base`` and ``original``: its
    entity ID, ``object_id_base`` and ``original_name`` at the start;
    ``words``: the parts of the full name its entity ID was made of (part,
    word), the part ``None`` for the name; ``number``: 1, or Home Assistant's
    number ("_2" ...)."""

    id: str
    entity_id: str
    base: str | None
    original: str | None
    words: list[list[str | None]]
    number: int

    @classmethod
    def from_data(cls, data: Any) -> Noted | None:
        """One stored entry; None when it is not one."""
        try:
            noted = cls(
                id=data["id"],
                entity_id=data["entity_id"],
                base=data["base"],
                original=data["original"],
                words=[list(word) for word in data["words"]],
                number=data["number"],
            )
        except KeyError, TypeError, ValueError:
            return None
        if (
            not isinstance(noted.id, str)
            or not isinstance(noted.entity_id, str)
            or not isinstance(noted.number, int)
            or not all(
                len(word) == 2 and all(i is None or isinstance(i, str) for i in word)
                for word in noted.words
            )
        ):
            return None
        return noted


def _layouts(registry: er.EntityRegistry) -> list[tuple[str | None, ...]]:
    layouts = [_DEVICE_AND_NAME]
    if hasattr(er, "EntityNamePart"):
        layouts.append(_AREA_DEVICE_AND_NAME)
    settings = getattr(registry, "settings", None)
    if (parts := getattr(settings, "entity_id_parts", None)) is not None:
        layouts.append(tuple(None if part == "entity" else str(part) for part in parts))
    return layouts


def _word_sets(
    hass: HomeAssistant, registry: er.EntityRegistry, item: er.RegistryEntry
) -> list[tuple[Word, ...]]:
    """The ways Home Assistant may have made the full name of the entity, as
    (part, word); the part None is the name of the entity."""
    device = dr.async_get(hass).async_get(item.device_id) if item.device_id else None
    sets: list[tuple[Word, ...]] = []
    if device is None or not item.has_entity_name:
        sets.append(((None, None),))
    if device is None:
        return sets
    areas = ar.async_get(hass)
    floors = fr.async_get(hass)
    for area_id in dict.fromkeys(
        area for area in (item.area_id, device.area_id, None) if area is not None
    ) or (None,):
        area = areas.async_get_area(area_id) if area_id else None
        floor = (
            floors.async_get_floor(area.floor_id)
            if area is not None and area.floor_id
            else None
        )
        for layout in _layouts(registry):
            for kind, device_name in (
                ("user_device", device.name_by_user),
                ("device", device.name),
            ):
                if not device_name:
                    continue
                values = {
                    "area": area.name if area is not None else None,
                    "device": device_name,
                    "floor": floor.name if floor is not None else None,
                }
                sets.append(
                    tuple(
                        (None, None)
                        if part is None
                        else (kind if part == "device" else part, values[part])
                        for part in layout
                        if part is None or values.get(part)
                    )
                )
    return list(dict.fromkeys(sets))


def _join(words: Iterable[Word], name: str) -> str:
    return " ".join(
        text for part, word in words if (text := name if part is None else word)
    )


def note_entry(
    hass: HomeAssistant, registry: er.EntityRegistry, item: er.RegistryEntry
) -> Noted | None:
    """The noted entry when Home Assistant gave the entity ID to the name of
    the entity, else None (an entity ID set in Home Assistant)."""
    base: str | None = getattr(item, "object_id_base", None)
    names = dict.fromkeys(name for name in (base, item.original_name) if name)
    for words in _word_sets(hass, registry, item):
        for name in names:
            number = given_number(item.domain, _join(words, name), item.entity_id)
            if number is not None:
                return Noted(
                    item.id,
                    item.entity_id,
                    base,
                    item.original_name,
                    [[part, name if part is None else word] for part, word in words],
                    number,
                )
    return None


def _store(hass: HomeAssistant, entry_id: str) -> Store[dict[str, Any]]:
    return Store(hass, STORAGE_VERSION, STORAGE_PREFIX + entry_id, private=True)


def _pairs(value: Any) -> list[tuple[str, str]]:
    if not isinstance(value, list):
        return []
    return [
        (item[0], item[1])
        for item in value
        if isinstance(item, list)
        and len(item) == 2
        and all(isinstance(part, str) for part in item)
    ]


class EntityIdNames:
    """The round of one config entry while it runs."""

    def __init__(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry[Any],
        store: Store[dict[str, Any]],
        data: dict[str, Any],
    ) -> None:
        self.hass = hass
        self.entry = entry
        self._store = store
        self.rounds: list[str] = [
            item for item in data.get("rounds", []) if isinstance(item, str)
        ]
        started = data.get("started")
        self.started = (
            dt_util.parse_datetime(started) if isinstance(started, str) else None
        ) or dt_util.utcnow()
        self.pending: list[Noted] = [
            noted
            for item in data.get("pending", [])
            if (noted := Noted.from_data(item)) is not None
        ]
        self.renamed: list[tuple[str, str]] = _pairs(data.get("renamed"))
        self.kept: list[tuple[str, str]] = _pairs(data.get("kept"))
        self._unsubscribe: list[Callable[[], None]] = []
        # Entity IDs moved away in this run of the entry: their entity removes
        # the state under the old entity ID right after the move.
        self._moved_from: set[str] = set()
        self._watch: Callable[[], None] | None = None
        self._watched: frozenset[str] = frozenset()
        self._scheduled = False
        self._closed = False
        self._changed = False
        # X129: whether an entity ID has a history of its own in the recorder,
        # the entity IDs still to ask for, and whether a question runs.
        self._recorded: dict[str, bool] = {}
        self._ask: set[str] = set()
        self._asking = False

    def data(self) -> dict[str, Any]:
        return {
            "rounds": sorted(self.rounds),
            "started": self.started.isoformat(),
            "pending": [asdict(noted) for noted in self.pending],
            "renamed": [list(pair) for pair in self.renamed],
            "kept": [list(pair) for pair in self.kept],
        }

    def note(self) -> None:
        """Note every entity ID Home Assistant gave to a name (the start of
        the round)."""
        registry = er.async_get(self.hass)
        self.pending = [
            noted
            for item in er.async_entries_for_config_entry(registry, self.entry.entry_id)
            if item.platform == DOMAIN
            and (noted := note_entry(self.hass, registry, item)) is not None
        ]
        self.rounds.append(ROUND)
        self.started = dt_util.utcnow()

    def keep_named_readings(self) -> bool:
        """N15: the readings named after 0.9.3 (X123) keep the entity ID of
        their unnamed reading and leave the list; True when one left."""
        registry = er.async_get(self.hass)
        left = [
            noted
            for noted in self.pending
            if not _named_reading(
                registry.async_get(noted.id), self.hass.config.language
            )
        ]
        if len(left) == len(self.pending):
            return False
        self.pending = left
        return True

    @property
    def open(self) -> bool:
        return dt_util.utcnow() - self.started < WINDOW

    @callback
    def start(self) -> None:
        """Follow the registry while entities wait; show the notices."""
        if not self.open:
            self.pending.clear()
        self._show_notices()
        if not self.pending:
            return
        self._unsubscribe.append(
            self.hass.bus.async_listen(
                er.EVENT_ENTITY_REGISTRY_UPDATED,
                self._registry_updated,
                event_filter=_names_changed,
            )
        )
        self._unsubscribe.append(
            async_track_time_interval(self.hass, self._sweep, SWEEP)
        )
        self._schedule()

    @callback
    def close(self) -> None:
        self._closed = True
        for unsubscribe in self._unsubscribe:
            unsubscribe()
        self._unsubscribe.clear()
        if self._watch is not None:
            self._watch()
            self._watch = None

    @callback
    def _registry_updated(self, event: Event[Any]) -> None:
        self._schedule()

    @callback
    def _state_changed(self, event: Event[Any]) -> None:
        self._schedule()

    @callback
    def _sweep(self, _now: datetime) -> None:
        self._schedule()

    @callback
    def _schedule(self) -> None:
        """Run on the next turn of the event loop: never inside the
        registration or the state write that triggered it."""
        if self._scheduled or self._closed:
            return
        self._scheduled = True
        self.hass.async_create_task(
            self._async_run(), f"{DOMAIN} entity ID names", eager_start=False
        )

    async def _async_run(self) -> None:
        self._run_safely()

    @callback
    def _run_safely(self) -> None:
        self._scheduled = False
        if self._closed:
            return
        try:
            self.run()
        except Exception as err:  # never keeps the entities from working
            log_failure(
                _LOGGER,
                logging.WARNING,
                "Entity IDs could not be changed to the current names",
                error=err,
            )

    @callback
    def run(self) -> None:
        """Move what can move now; keep waiting for the rest."""
        self._changed = False
        if not self.open and self.pending:
            self.pending.clear()
            self._changed = True
        registry = er.async_get(self.hass)
        progress = True
        while progress and self.pending:
            progress = False
            for noted in sorted(self.pending, key=lambda item: (item.number, item.id)):
                outcome = self._resolve(registry, noted)
                if outcome in (_DONE, _MOVED):
                    self.pending.remove(noted)
                    self._changed = True
                progress = progress or outcome in (_MOVED, _MOVED_WAITING)
        if self._changed:
            self.hass.async_create_task(self._store.async_save(self.data()))
            self._show_notices()
        if not self.pending:
            self.close()
            return
        if self._ask:
            self._ask_recorder()
        self._watch_states(registry)

    def _resolve(self, registry: er.EntityRegistry, noted: Noted) -> str:
        """What became of one noted entity (``_WAIT``, ``_DONE``, ``_MOVED`` or
        ``_MOVED_WAITING``: moved, and its name may still change)."""
        item = registry.async_get(noted.id)
        if item is None or item.config_entry_id != self.entry.entry_id:
            return _DONE
        # The name Home Assistant makes the entity ID of; the shown name
        # alone may change before (a reading next to its control gets
        # "(state)" while its entity waits to be registered).
        base: str | None = getattr(item, "object_id_base", None)
        if base is None and noted.base is None:
            name, before = item.original_name, noted.original
        else:
            name, before = base, noted.base
        words = self._words(noted)
        device_only = name == before
        if device_only and words == [(part, word) for part, word in noted.words]:
            # Registered again with its name and device name of before.
            return _DONE if _added(self.hass, item) else _WAIT
        if not name:
            return _DONE
        full_name = _join(words, name)
        target = given_entity_id(item.domain, full_name)
        if item.entity_id != noted.entity_id:
            # Moved since the start: by the move of the renamed readings of
            # 0.9.3-beta.7 to the same entity ID, or set in Home Assistant.
            if item.entity_id == target:
                self._note_renamed(noted.entity_id, target)
            return _DONE
        if target == item.entity_id:
            return _DONE if not device_only or _added(self.hass, item) else _WAIT
        if not item.disabled and not _added(self.hass, item):
            return _WAIT  # never while Home Assistant adds the entity
        if noted.number > 1 and self._lower_waits(noted):
            return _WAIT
        if target in self._moved_from and self.hass.states.get(target) is not None:
            # The entity that had it still removes its state there.
            return _WAIT
        if not _free(self.hass, registry, target):
            if noted.number > 1:
                # Its number of before: Home Assistant's next free number.
                target = registry.async_get_available_entity_id(
                    item.domain, full_name, current_entity_id=item.entity_id
                )
            elif self._held_by_waiting(registry, target, noted):
                return _WAIT
            else:
                self.kept.append((item.entity_id, target))
                return _DONE
        recorded = self._recorded_before(target)
        if recorded is None:
            return _WAIT  # the recorder is asked; runs again with its answer
        if recorded:
            # X129: Home Assistant would keep the history under the old
            # entity ID and continue the other one under the new.
            self.kept.append((item.entity_id, target))
            return _DONE
        try:
            registry.async_update_entity(item.entity_id, new_entity_id=target)
        except ValueError as err:
            log_failure(
                _LOGGER, logging.WARNING, "An entity ID could not be changed", error=err
            )
            self.kept.append((item.entity_id, target))
            return _DONE
        self._note_renamed(item.entity_id, target)
        self._moved_from.add(item.entity_id)
        if device_only and item.disabled:
            # Only its device has another name yet: a disabled entity may
            # still be registered with another name of its own.
            noted.entity_id, noted.number = target, 1
            noted.words = [[part, word] for part, word in words]
            self._changed = True
            return _MOVED_WAITING
        return _MOVED

    def _recorded_before(self, entity_id: str) -> bool | None:
        """Whether the entity ID has a history of its own in the recorder;
        None while the recorder is still to answer."""
        if entity_id in self._moved_from or DATA_INSTANCE not in self.hass.data:
            return False
        if (recorded := self._recorded.get(entity_id)) is None:
            self._ask.add(entity_id)
        return recorded

    @callback
    def _ask_recorder(self) -> None:
        if self._asking or self._closed:
            return
        self._asking = True
        self.entry.async_create_background_task(
            self.hass, self._async_ask(), f"{DOMAIN} entity ID history"
        )

    async def _async_ask(self) -> None:
        asked = frozenset(self._ask)
        try:
            found = await _async_recorded(self.hass, asked)
        except Exception as err:  # as without a recorder: nothing is taken
            log_failure(
                _LOGGER,
                logging.WARNING,
                "The recorder could not say which entity IDs have a history",
                error=err,
            )
            found = frozenset()
        self._recorded.update((entity_id, entity_id in found) for entity_id in asked)
        self._ask -= asked
        self._asking = False
        self._schedule()

    def _note_renamed(self, old: str, new: str) -> None:
        """One change in the notice; a second move of the same entity
        continues its first one."""
        for index, (first, moved) in enumerate(self.renamed):
            if moved == old:
                self.renamed[index] = (first, new)
                return
        self.renamed.append((old, new))

    def _words(self, noted: Noted) -> list[Word]:
        """The parts in front with the device name of the integration of now."""
        registry = er.async_get(self.hass)
        item = registry.async_get(noted.id)
        device = (
            dr.async_get(self.hass).async_get(item.device_id)
            if item is not None and item.device_id
            else None
        )
        words: list[Word] = []
        for part, word in noted.words:
            # The device name of the integration follows its name of now; a
            # device name set in Home Assistant stays as it was.
            if part == "device" and device is not None and device.name:
                word = device.name
            words.append((part, word))
        return words

    def _lower_waits(self, noted: Noted) -> bool:
        """Another waiting entity had the same full name with a lower number
        (or none): it moves first, so that the numbers stay in their order."""
        domain = noted.entity_id.partition(".")[0]
        old = " ".join(word for _part, word in noted.words if word)
        return any(
            other is not noted
            and other.entity_id.partition(".")[0] == domain
            and (number := given_number(domain, old, other.entity_id)) is not None
            and number < noted.number
            for other in self.pending
        )

    def _held_by_waiting(
        self, registry: er.EntityRegistry, target: str, noted: Noted
    ) -> bool:
        """The entity ID is one of another waiting entity, which may move."""
        holder = registry.async_get(target)
        return holder is not None and any(
            other is not noted and other.id == holder.id for other in self.pending
        )

    @callback
    def _watch_states(self, registry: er.EntityRegistry) -> None:
        """Run again when a waiting entity writes its state (it is added) or
        an entity that moved away removes its old state. A disabled entity
        writes no state (enabled, its entry loads again)."""
        watched = frozenset(
            item.entity_id
            for noted in self.pending
            if (item := registry.async_get(noted.id)) is not None and not item.disabled
        ) | {
            entity_id
            for entity_id in self._moved_from
            if self.hass.states.get(entity_id) is not None
        }
        if watched == self._watched and self._watch is not None:
            return
        if self._watch is not None:
            self._watch()
        self._watched = watched
        self._watch = async_track_state_change_event(
            self.hass, watched, self._state_changed
        )

    @callback
    def _show_notices(self) -> None:
        """One notice per kind; with more than ``PAGE`` changes in numbered
        parts (X129), the first part under the ID of the single notice."""
        issues = ir.async_get(self.hass)
        for issue, pairs in ((RENAMED_ISSUE, self.renamed), (KEPT_ISSUE, self.kept)):
            first = f"{issue}_{self.entry.entry_id}"
            pages = (
                [pairs[start : start + PAGE] for start in range(0, len(pairs), PAGE)]
                if self.open
                else []
            )
            for domain, issue_id in tuple(issues.issues):
                part = issue_id.removeprefix(f"{first}_")
                if (
                    domain == DOMAIN
                    and part != issue_id
                    and part.isdigit()
                    and int(part) > len(pages)
                ):
                    ir.async_delete_issue(self.hass, DOMAIN, issue_id)
            if not pages:
                ir.async_delete_issue(self.hass, DOMAIN, first)
                continue
            for number, page in enumerate(pages, 1):
                placeholders = {
                    "count": str(len(pairs)),
                    "entities": ", ".join(old + _ARROW + new for old, new in page),
                }
                if len(pages) > 1:
                    placeholders |= {"page": str(number), "pages": str(len(pages))}
                ir.async_create_issue(
                    self.hass,
                    DOMAIN,
                    first if number == 1 else f"{first}_{number}",
                    is_fixable=False,
                    is_persistent=False,
                    severity=ir.IssueSeverity.WARNING,
                    # Removing the entry removes its notices.
                    data={"entry_id": self.entry.entry_id},
                    translation_key=issue if len(pages) == 1 else f"{issue}_pages",
                    translation_placeholders=placeholders,
                )


@callback
def _names_changed(event_data: Mapping[str, Any]) -> bool:
    return event_data["action"] == "update" and not _NAME_FIELDS.isdisjoint(
        event_data["changes"]
    )


def _added(hass: HomeAssistant, item: er.RegistryEntry) -> bool:
    """Home Assistant added the entity: it wrote a state of its own (not the
    one it keeps for an entity not added yet)."""
    state = hass.states.get(item.entity_id)
    return state is not None and not state.attributes.get(ATTR_RESTORED)


def _free(hass: HomeAssistant, registry: er.EntityRegistry, entity_id: str) -> bool:
    return not registry.async_is_registered(entity_id) and hass.states.async_available(
        entity_id
    )


async def _async_recorded(
    hass: HomeAssistant, entity_ids: frozenset[str]
) -> frozenset[str]:
    """The entity IDs with states or statistics of their own in the recorder;
    none without a recorder or without its database."""
    if DATA_INSTANCE not in hass.data or not entity_ids:
        return frozenset()
    from homeassistant.helpers.recorder import get_instance

    instance = get_instance(hass)
    # Shielded: an unloaded entry must never cancel the recorder's future.
    if not await asyncio.shield(instance.async_db_ready):
        return frozenset()
    return await instance.async_add_executor_job(
        _recorded_ids, hass, sorted(entity_ids)
    )


def _recorded_ids(hass: HomeAssistant, entity_ids: list[str]) -> frozenset[str]:
    """In the recorder's executor: the entity IDs with a row in the states or
    statistics metadata (what keeps Home Assistant from moving a history)."""
    from homeassistant.components.recorder.statistics import get_metadata
    from homeassistant.helpers.recorder import get_instance, session_scope

    instance = get_instance(hass)
    found: set[str] = set()
    for start in range(0, len(entity_ids), _ASK_CHUNK):
        chunk = entity_ids[start : start + _ASK_CHUNK]
        found.update(get_metadata(hass, statistic_ids=set(chunk)))
        with session_scope(hass=hass, read_only=True) as session:
            found.update(
                entity_id
                for entity_id, metadata_id in instance.states_meta_manager.get_many(
                    chunk, session, False
                ).items()
                if metadata_id is not None
            )
    return frozenset(found)


async def async_start_entity_id_names(
    hass: HomeAssistant, entry: ConfigEntry[Any]
) -> None:
    """Start or continue the round of this entry before any of its entities
    is added; never keeps the entry from starting.

    At the first start the entity IDs are noted and the marker is saved; an
    unreadable marker counts as not started (noting again finds only entity
    IDs Home Assistant gave to the names in the registry then)."""
    store = _store(hass, entry.entry_id)
    try:
        try:
            stored = await store.async_load()
        except Exception as err:  # an unreadable file starts the round again
            log_failure(
                _LOGGER,
                logging.WARNING,
                "The list of entity IDs to change could not be read",
                error=err,
            )
            stored = None
        names = EntityIdNames(
            hass, entry, store, stored if isinstance(stored, dict) else {}
        )
        first = ROUND not in names.rounds
        if first:
            names.note()
        if names.keep_named_readings() or first:
            await store.async_save(names.data())
        if first and names.pending:
            _LOGGER.debug(
                "%d entity IDs may follow the current names", len(names.pending)
            )
        names.start()
        entry.async_on_unload(names.close)
    except Exception as err:  # optional: the entry starts in any case
        log_failure(
            _LOGGER,
            logging.WARNING,
            "Entity IDs could not be changed to the current names",
            error=err,
        )


async def async_remove_entity_id_names(hass: HomeAssistant, entry_id: str) -> None:
    """Delete the file of a removed entry; none is fine."""
    await _store(hass, entry_id).async_remove()
