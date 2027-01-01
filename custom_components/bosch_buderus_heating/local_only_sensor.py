"""Sensor entities for readings only the local access provides (P45)."""

from __future__ import annotations

import asyncio
import re
from collections.abc import Callable, Collection, Mapping
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from functools import partial
from time import monotonic
from types import MappingProxyType
from typing import TYPE_CHECKING, Protocol, cast

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorStateClass,
)
from homeassistant.const import EntityCategory, UnitOfTemperature
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from homeassistant.util import dt as dt_util
from homeassistant.util.hass_dict import HassKey

from .const import DOMAIN
from .control import HeldCapabilities
from .device import (
    device_info_for_resource,
    grouped_entity_name,
    numbered_heat_pump_name,
)
from .discovery_partial import waits_for_names
from .entity_scheme import (
    Scheme,
    app_local_only,
    cloud_feeds_local_only,
    moves_entries,
    resource_unique_id,
    scheme,
)
from .i18n import localize
from .local_only import (
    CONCENTRATION,
    ENUM_KINDS,
    FLAG,
    FLOW,
    GENERIC,
    HUMIDITY,
    MAX_STATES,
    PERCENT,
    POWER,
    PRESSURE,
    ROTATION,
    TEMPERATURE,
    LocalOnlyDefinition,
    below_measuring_range,
    below_range_attributes,
    definition_for,
    diagnostic,
    entity_name,
    group_path_for,
    heat_pump_number,
    named_spec,
    native_value,
    state_class,
    state_options,
    static_unit,
    stored_unit_and_class,
    unit_and_class,
)
from .local_only_pair import fixed_definition, paired_reading, reviewed_definition
from .observations import ValueStatus
from .resource_catalog import entity_enabled_by_default, resource_name
from .state_twins import StateTwinName
from .update_gate import untouched

if TYPE_CHECKING:
    from homeassistant.helpers.device_registry import DeviceInfo
    from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

    from .coordinator import BoschBuderusDataUpdateCoordinator
    from .local_selection import LocalSelection
    from .observations import Observation
    from .platform_scope import DiscoveryLifecycle

UNIQUE_ID_PART = ":local_only:"
# Integration-owned entity registry options of a local-only sensor (8C-c).
OPTIONS_KEY = DOMAIN
NATIVE_UNIT = "native_unit"
# Readings offered as generic local-only sensors because of their type (3A).
NUMBER_TYPES = frozenset({"floatValue", "integerValue"})
# Running hand-overs (8C-c while running) per entry and gateway, by path.
_HAND_OVERS: HassKey[dict[tuple[str | None, str], dict[str, asyncio.Task[None]]]] = (
    HassKey(f"{DOMAIN}.local_only_hand_overs")
)
# Local-only entities handed to Home Assistant but not added yet, per entry
# and gateway: path and when. A cloud sensor of such a path waits (bounded).
_PENDING_ADDS: HassKey[dict[tuple[str | None, str], dict[str, float]]] = HassKey(
    f"{DOMAIN}.local_only_pending_adds"
)
PENDING_ADD_SECONDS = 60.0
_PRECISION = {
    TEMPERATURE: 1,
    POWER: 0,
    FLOW: 0,
    PERCENT: 0,
    HUMIDITY: 0,
    ROTATION: 0,
    CONCENTRATION: 0,
    PRESSURE: 1,
}
# #73: translates the measuring range attribute of the volume flows.
FLOW_TRANSLATION_KEY = "volume_flow"
# Value, unit and device class of a shown reading.
type _Shape = tuple[int | float | str | None, str | None, SensorDeviceClass | None]


def local_only_suffix(path: str) -> str:
    """The unique ID of a local-only reading after ``<gateway>:``."""
    return f"{UNIQUE_ID_PART[1:]}{path.strip('/').replace('/', ':')}"


def local_only_unique_id(gateway_id: str, path: str) -> str:
    return f"{gateway_id}:{local_only_suffix(path)}"


class BoschBuderusLocalOnlySensor(
    StateTwinName,
    HeldCapabilities,
    CoordinatorEntity["BoschBuderusDataUpdateCoordinator"],
    SensorEntity,
):
    """One reading that only the local access of this plant provides."""

    # LAT01 C: it always shows the local reading (fast reads may choose it).
    shows_local_reading = True
    _attr_has_entity_name = True
    # OA-11c (NFR-LE-07): the access the reading is shown from changes with
    # every reading the other access fills in: shown, but not recorded.
    _unrecorded_attributes = frozenset({"source"})
    # O30: the native unit of the last reading, kept while there is none.
    _held_unit: str | None = None
    # The device class that goes with that unit, kept the same way. Without
    # it a reading that is missing for a while (Home Assistant stopping, a
    # pause after a timeout, the first minutes after a start) would write the
    # entity without its class, and Home Assistant would drop the class and
    # the display precision from the registry until the next reading.
    _held_class: SensorDeviceClass | None = None
    _class_held = False

    def __init__(
        self,
        coordinator: BoschBuderusDataUpdateCoordinator,
        path: str,
        definition: LocalOnlyDefinition,
    ) -> None:
        super().__init__(coordinator)
        self._path = path
        self._definition = definition
        self._options_seen: tuple[str, ...] = definition.options
        language = coordinator.hass.config.language
        name = entity_name(definition, path, language)
        if (heat_pump := heat_pump_number(definition, path)) is not None:
            # m20, B2: never "Heat generator 2" while the type is not read yet.
            self._attr_name = numbered_heat_pump_name(heat_pump, name, language)
        else:
            self._attr_name = grouped_entity_name(
                coordinator, group_path_for(definition, path) or path, name
            )
        self._attr_unique_id = local_only_unique_id(
            coordinator.gateway.gateway_id, path
        )
        self._attr_entity_registry_enabled_default = definition.enabled
        self._attr_translation_key = definition.translation_key or (
            FLOW_TRANSLATION_KEY if definition.kind == FLOW else None
        )
        self._attr_state_class = state_class(definition)
        # Fixed, so the shown precision does not depend on whether a reading
        # had arrived when Home Assistant registered the entity.
        self._attr_suggested_display_precision = _PRECISION.get(definition.kind)
        if definition.suggested_unit is not None and static_unit(definition)[0]:
            # C7-4: applies when Home Assistant registers the entity (an
            # existing entry keeps the unit it shows); only with a fixed
            # unit, so it is valid also before the first reading.
            self._attr_suggested_unit_of_measurement = definition.suggested_unit
        if diagnostic(definition):
            self._attr_entity_category = EntityCategory.DIAGNOSTIC
        if definition.kind in ENUM_KINDS:
            self._attr_device_class = SensorDeviceClass.ENUM
            self._attr_options = list(definition.options)

    @property
    def resource_path(self) -> str:
        return self._path

    def _reading(self) -> Observation | None:
        return self._sourced_reading()[0]

    def _sourced_reading(self) -> tuple[Observation | None, str | None]:
        """The shown reading and where it came from (``local``/``cloud``).

        Within an update pass worked out once: one state write reads the
        availability, value, unit, class, options and attributes from it.
        """
        if (plant := _plant_view(self.coordinator)) is not None:
            # P49b: the local plant view also offers documented readings
            # without a reviewed entry.
            reading = plant.local_only_reading(self._path)
            return reading, "local" if reading is not None else None
        selection = self.coordinator.local_selection
        if selection is None:
            return self._selected_reading(None)
        return selection._cached(
            ("local_only_sourced", id(self)),
            partial(self._selected_reading, selection),
        )

    def _selected_reading(
        self, selection: LocalSelection | None
    ) -> tuple[Observation | None, str | None]:
        local = selection.local_only_reading(self._path) if selection else None
        if self._path in self.coordinator.resources:
            # The cloud offers this reading as well: its second source; the
            # entity stays (only reviewed readings get here, see
            # ``keeps_local_entity``).
            return paired_reading(self.coordinator, self._path, local)
        return local, "local" if local is not None else None

    @property
    def options(self) -> list[str] | None:
        """C5: the reviewed states and every state the device declared since
        Home Assistant started; options only grow while it runs."""
        if self._definition.kind not in ENUM_KINDS:
            return None
        current = state_options(self._definition, self._reading())
        grown = tuple(dict.fromkeys((*self._options_seen, *current)))
        self._options_seen = grown[:MAX_STATES]
        return list(self._options_seen)

    @property
    def device_info(self) -> DeviceInfo:
        return device_info_for_resource(self.coordinator, self._path)

    def _shape(self) -> _Shape | None:
        """Value, unit and device class of the current reading; None without one.

        Within an update pass worked out once, like the reading it follows from.
        """
        selection = self.coordinator.local_selection
        if selection is None or _plant_view(self.coordinator) is not None:
            return self._current_shape()
        return selection._cached(("local_only_shape", id(self)), self._current_shape)

    def _current_shape(self) -> _Shape | None:
        reading, source = self._sourced_reading()
        if reading is None:
            return None
        definition = self._definition
        if definition.kind in ENUM_KINDS:
            return native_value(definition, reading), None, SensorDeviceClass.ENUM
        # The value as reported, 0 included: the used setpoints of an energy
        # manager also show 0 while none is connected (0.9.2).
        value = native_value(definition, reading)
        if reading.status is ValueStatus.UNKNOWN_UNIT:
            return value, None, None  # C7: the number, without an unknown unit
        mapped = unit_and_class(definition, reading.unit)
        if (
            reading.unit is None
            and source == "cloud"
            and (mapped is None or mapped[0] is None)
            and (kept := self._stored_shape()) is not None
        ):
            # OA-U-24 (plan 3.16): a reading of another source than the local
            # access that registered the entity, without a unit, takes the
            # unit stored with the last reading where the quantity fits;
            # class and state class stay with it.
            mapped = kept
        if mapped is None:
            return None, None, None  # another quantity: never shown
        unit, device_class = mapped
        return value, unit, device_class

    def _stored_shape(self) -> tuple[str | None, SensorDeviceClass | None] | None:
        """Unit and class of the unit stored with the last reading (8C-c), if
        it fits this entity's quantity; None otherwise."""
        entry = self._registry_row()
        stored = entry.options.get(OPTIONS_KEY) if entry is not None else None
        unit = stored.get(NATIVE_UNIT) if stored is not None else None
        if not isinstance(unit, str):
            return None
        mapped = stored_unit_and_class(self._definition, unit)
        return mapped if mapped is not None and mapped[0] is not None else None

    @property
    def available(self) -> bool:
        """Only a current local reading; there is no cloud value to fall back
        to. Never without a source (``sourceless``)."""
        return self._shape() is not None and not self.sourceless

    @property
    def sourceless(self) -> bool:
        """Plan 3.16 (E16, BA-1, OA-11b): no source of the plant delivers this
        entity any more: no local access is configured, the cloud does not
        feed local single entities (the app, BA-2) and does not keep it as the
        entity of a path it offers (D19, ``keeps_local_entity``). It stays
        unavailable without a source at once, as the stand-in a reload or new
        start builds for its registry entry (rule of existence), until the
        user removes it. Within an update pass worked out once."""
        selection = self.coordinator.local_selection
        if (
            selection is None
            or _plant_view(self.coordinator) is not None
            or selection.has_configured_local_access
        ):
            return False
        return bool(
            selection._cached(("local_only_sourceless", id(self)), self._no_source)
        )

    def _no_source(self) -> bool:
        # As after a new start (``discover`` of track_local_only_sensors):
        # without a local access only a cloud that feeds local single
        # entities, or a path the cloud offers and keeps this entity for (D19)
        # with a form to show (a fixed one or a number), makes it again.
        if cloud_feeds_local_only(self.coordinator):
            return False
        path = self._path
        return not (
            path in self.coordinator.resources
            and keeps_local_entity(self.coordinator, path)
            and _cloud_definition(self.coordinator, path) is not None
        )

    @property
    def extra_state_attributes(self) -> dict[str, str] | None:
        """#73: a flow below the sensor's measuring range is unknown; the
        attributes tell it apart from a missing reading and name the state
        the device reported (``reported_state: low_flow``).

        A reading the cloud offers as well names the source it is shown
        from (``source``), like every paired entity."""
        if self._shape() is None:
            return None
        reading, source = self._sourced_reading()
        attributes: dict[str, str] = {}
        if (
            self._definition.kind not in ENUM_KINDS
            and reading is not None
            and below_measuring_range(reading)
        ):
            attributes.update(below_range_attributes())
        if source is not None and (
            self._path in self.coordinator.resources
            # 0f no. 26: under a cloud, a reading only the local access has
            # names its source too (the local plant view has no other one).
            or _plant_view(self.coordinator) is None
        ):
            attributes["source"] = source
        return attributes or None

    @property
    def native_value(self) -> int | float | str | None:
        shape = self._shape()
        value = shape[0] if shape is not None else None
        if self._definition.kind in ENUM_KINDS and value not in (self.options or ()):
            return None  # never a state outside the options
        return value

    @property
    def native_unit_of_measurement(self) -> str | None:
        if self._definition.kind in ENUM_KINDS:
            return None  # LOE-2: a state never has a unit
        shape = self._shape()
        if shape is not None and shape[1] is not None:
            self._held_unit = shape[1]
            return shape[1]
        if (unit := static_unit(self._definition)[0]) is not None:
            return unit
        if shape is not None:
            # LOE-2: a current reading without a (known) unit shows none; the
            # last unit is kept only while there is no reading (O30).
            return None
        if self._held_unit is None and (stored := self._stored_shape()) is not None:
            # The unit stored with the last reading before a restart (8C-c),
            # only where it fits this entity's quantity.
            self._held_unit = stored[0]
        return self._held_unit

    @property
    def state_class(self) -> SensorStateClass | None:
        """Generic signals: a measurement when their unit is one (#80)."""
        if self._definition.kind != GENERIC:
            return self._attr_state_class
        return state_class(self._definition, self.native_unit_of_measurement)

    @property
    def device_class(self) -> SensorDeviceClass | None:
        if self._definition.kind in ENUM_KINDS:
            return SensorDeviceClass.ENUM
        fixed = static_unit(self._definition)[1]
        shape = self._shape()
        if shape is not None:
            if shape[1] is not None:
                # Held together with the unit (see native_unit_of_measurement).
                self._held_class, self._class_held = shape[2], True
            return shape[2] if shape[2] is not None else fixed
        if fixed is not None:
            return fixed
        if not self._class_held:
            # Before the first reading after a restart: the class the registry
            # kept from the last state write, like the stored unit.
            return self._registered_class()
        return self._held_class

    def _registered_class(self) -> SensorDeviceClass | None:
        entry = self._registry_row()
        stored = entry.original_device_class if entry is not None else None
        try:
            return SensorDeviceClass(stored) if stored else None
        except ValueError:
            return None

    def _registry_row(self) -> er.RegistryEntry | None:
        """The registry entry of this entity. While Home Assistant registers
        the entity it has no entry yet, but asks for unit and class first and
        writes what it gets into the entry it keeps: then the entry of its
        unique ID from before (ON-2-T7: else the stored unit was lost, the
        entry and its later stand-in kept none)."""
        entry = self.registry_entry
        if entry is None and self.hass is not None and self.unique_id is not None:
            platform = getattr(getattr(self, "platform", None), "platform_name", None)
            registry = er.async_get(self.hass)
            entity_id = registry.async_get_entity_id(
                "sensor", platform or DOMAIN, self.unique_id
            )
            entry = registry.async_get(entity_id) if entity_id is not None else None
        return entry

    async def async_update(self) -> None:
        """Local readings arrive by themselves; never start a cloud poll (P40)."""

    @callback
    def _handle_coordinator_update(self) -> None:
        if _plant_view(self.coordinator) is None and untouched(
            self.coordinator, (self._path,)
        ):
            return  # X16: a pass of local readings that left this one as is
        super()._handle_coordinator_update()
        self._remember_unit()

    @callback
    def _remember_unit(self) -> None:
        """Keep the native unit of the last reading, for a later hand-over
        to the cloud's sensor (8C-c, P49b).

        Home Assistant registers only the displayed unit, and only when the
        entity is added, possibly before its first reading.
        """
        entry = self.registry_entry
        if entry is None or self.hass is None or self._shape() is None:
            return
        # LOE-2: a state stores no unit, also over one stored by an earlier
        # numeric form of the same reading.
        unit = (
            None
            if self._definition.kind in ENUM_KINDS
            else _text(self.native_unit_of_measurement)
        )
        if unit is None and self._definition.kind not in ENUM_KINDS:
            return  # another quantity or no unit now: keep the last real one
        stored = dict(entry.options.get(OPTIONS_KEY) or {})
        if NATIVE_UNIT not in stored or stored[NATIVE_UNIT] != unit:
            er.async_get(self.hass).async_update_entity_options(
                self.entity_id, OPTIONS_KEY, {**stored, NATIVE_UNIT: unit}
            )

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        selection = self.coordinator.local_selection
        if selection is not None:
            selection.track_local_only(self._path)
            self.async_on_remove(partial_untrack(selection, self._path))
        self._remember_unit()


def installation_date_unique_id(gateway_id: str) -> str:
    """C7-3: the derived installation date of a gateway."""
    return f"{gateway_id}:installation_date"


INSTALLATION_DATE_PATHS = frozenset(
    f"/signals/SC.InstallationDate.{part}" for part in ("Day", "Month", "Year")
)


class BoschBuderusInstallationDateSensor(
    CoordinatorEntity["BoschBuderusDataUpdateCoordinator"],
    SensorEntity,
):
    """C7-3: the installation date, from its three local signals.

    The year counts from 2000. Unavailable while a part is missing or reports
    a declared marker (for example INVALID); unknown when the parts give no
    real date or a date in the future.
    """

    _attr_has_entity_name = True
    _attr_device_class = SensorDeviceClass.DATE
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, coordinator: BoschBuderusDataUpdateCoordinator) -> None:
        super().__init__(coordinator)
        self._attr_name = grouped_entity_name(
            coordinator,
            "/system",
            localize(
                coordinator.hass.config.language,
                "Installationsdatum",
                "Installation date",
            ),
        )
        self._attr_unique_id = installation_date_unique_id(
            coordinator.gateway.gateway_id
        )

    @property
    def device_info(self) -> DeviceInfo:
        return device_info_for_resource(self.coordinator, "/system")

    def _part(self, name: str) -> int | None:
        path = f"/signals/SC.InstallationDate.{name}"
        reading: Observation | None
        if (plant := _plant_view(self.coordinator)) is not None:
            reading = plant.local_only_reading(path)
        else:
            selection = self.coordinator.local_selection
            reading = selection.local_only_reading(path) if selection else None
        if reading is None or reading.status not in (
            ValueStatus.VALID,
            ValueStatus.UNKNOWN_UNIT,
        ):
            return None  # missing, or a declared marker (STATE_MARKER)
        value = reading.value
        if isinstance(value, bool) or not isinstance(value, int | Decimal):
            return None
        return int(value) if value == int(value) else None

    @property
    def native_value(self) -> date | None:
        day, month, year = (self._part(name) for name in ("Day", "Month", "Year"))
        if day is None or month is None or year is None or not 0 <= year <= 99:
            return None
        try:
            installed = date(2000 + year, month, day)
        except ValueError:
            return None
        # A controller that was never given a date reports a placeholder
        # (for example year 60); a date after today is no installation date.
        return None if installed > dt_util.now().date() else installed

    @property
    def available(self) -> bool:
        # Readable parts that give no plausible date show as unknown; only
        # missing parts or a declared marker make the entity unavailable.
        return all(self._part(name) is not None for name in ("Day", "Month", "Year"))

    async def async_update(self) -> None:
        """Local readings arrive by themselves; never start a cloud poll."""


class _LocalPlantView(Protocol):
    def local_plant_sensors(self) -> Mapping[str, LocalOnlyDefinition]: ...

    def local_only_reading(self, path: str) -> Observation | None: ...


def _plant_view(
    coordinator: BoschBuderusDataUpdateCoordinator,
) -> _LocalPlantView | None:
    """The coordinator as a local plant view (P49b), else None."""
    if getattr(coordinator, "read_only_view", False) is not True:
        return None
    return cast("_LocalPlantView", coordinator)


def partial_untrack(selection: LocalSelection, path: str) -> Callable[[], None]:
    @callback
    def untrack() -> None:
        selection.untrack_local_only(path)

    return untrack


def track_local_only_sensors(
    entry: DiscoveryLifecycle,
    coordinator: BoschBuderusDataUpdateCoordinator,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add an entity for each local-only path the local access could read.

    At setup, entries of paths the cloud now offers are handed over (8C-c);
    entries of a removed local access stay (E16, ``local_only_cleanup``):
    unavailable, so adding the access again restores them with their
    settings.
    """
    seen: set[str] = set()
    superseded: set[str] = set()
    date_added: list[bool] = []
    if (plant := _plant_view(coordinator)) is not None:
        _track_plant_sensors(entry, coordinator, plant, async_add_entities)
        return
    selection = coordinator.local_selection
    if selection is not None:
        clean_registered_local_only(coordinator)
        # 4A (P49b): entities the local plant view created for documented
        # readings without a reviewed entry stay served; none are added.
        selection.serve_registered_local_only(_registered_extended(coordinator))
    if _installation_date_registered(coordinator):
        # LO-6: a registered installation date stays an entity object, also
        # while no source delivers its parts (unavailable until they come).
        date_added.append(True)
        async_add_entities([BoschBuderusInstallationDateSensor(coordinator)])

    # The local single entities registered when this source started.
    at_start = _registered_paths(coordinator)

    @callback
    def discover() -> None:
        selection = coordinator.local_selection
        if selection is None:
            return
        local = selection.has_configured_local_access
        kept = _kept_cloud_paths(coordinator)
        if not local and not cloud_feeds_local_only(coordinator) and not kept:
            # BA-2: no active source of the plant delivers such a path; D19:
            # an entity kept for a path the cloud offers shows its reading.
            return
        additions: list[SensorEntity] = []
        forms: dict[str, LocalOnlyDefinition] = {}

        def build(path: str, definition: LocalOnlyDefinition) -> None:
            seen.add(path)
            forms[path] = definition
            additions.append(BoschBuderusLocalOnlySensor(coordinator, path, definition))

        with selection.update_pass():
            observations = selection.local_only_observations() if local else {}
            # ON-N3: with a local access, a registered local single entity of
            # a fixed form is its object at once, unavailable until its
            # reading (a new start of the source between two slow local
            # reads left a stand-in without a source otherwise).
            registered = at_start if local else frozenset()
            for path in sorted(set(observations) | kept | registered):
                if path in seen:
                    continue
                if path in coordinator.resources and not keeps_local_entity(
                    coordinator, path
                ):
                    continue  # a cloud resource keeps its own entity
                observation = observations.get(path)
                if observation is None:
                    # A kept or registered entity without a current local
                    # reading: added when its form is fixed (or, fed by a
                    # cloud of its own, BA-2, from the cloud's).
                    if (
                        definition := _cloud_definition(coordinator, path)
                    ) is not None and not _waits_for_names(
                        coordinator, path, definition, at_start
                    ):
                        build(path, definition)
                    continue
                from .local_plant_view import local_sensor

                # C7: the same rules as the local plant view; C10-b: the
                # registered form, undecided ones are asked again later.
                sensor, _ = local_sensor(
                    observation,
                    registered=partial(
                        registered_form,
                        coordinator.hass,
                        coordinator.gateway.gateway_id,
                    ),
                )
                if sensor is None or _waits_for_names(
                    coordinator, path, sensor.definition, at_start
                ):
                    continue
                build(path, sensor.definition)
            if local:
                # ON-N4 (K-4): a local single entity the view that handed over
                # built stays an object of its source while its reading is
                # not current (between two reads): built with its form.
                for path, definition in coordinator.carried_local_only.items():
                    if path in seen or (
                        path in coordinator.resources
                        and not keeps_local_entity(coordinator, path)
                    ):
                        continue
                    build(path, definition)
            if not date_added and seen >= INSTALLATION_DATE_PATHS:
                date_added.append(True)
                additions.append(BoschBuderusInstallationDateSensor(coordinator))
        if forms:
            # ON-N4 (K-4): what a next source of the binding takes over
            # (managed_pointt.carry_over); replaced, never changed in place.
            coordinator.local_only_forms = MappingProxyType(
                {**coordinator.local_only_forms, **forms}
            )
        # A path the cloud offers later (for example after a new discovery):
        # its cloud entity takes over; the entry is handed over when that is
        # unambiguous (8C-c); one nobody uses goes as before, one in use
        # stays (``local_only_cleanup.hand_over_verdict``). A reviewed one
        # stays (``hand_over_while_running`` skips it).
        if taken := (seen & set(coordinator.resources)) - superseded:
            superseded.update(taken)
            hand_over_while_running(coordinator, taken)
        if additions:
            _note_pending_adds(
                coordinator,
                [
                    item.resource_path
                    for item in additions
                    if isinstance(item, BoschBuderusLocalOnlySensor)
                ],
            )
            async_add_entities(additions)

    discover()
    entry.async_on_unload(coordinator.async_add_listener(discover))


def clean_registered_local_only(
    coordinator: BoschBuderusDataUpdateCoordinator,
) -> None:
    """At setup, before any entity of the platform is added: hand over the
    entries of paths the cloud offers (8C-c) and start the check of the
    entries without a possible source (E16, the one cleanup path:
    ``local_only_cleanup``). Nothing in use is removed; entries of a removed
    local access stay. Repeating it changes nothing."""
    if _plant_view(coordinator) is not None:
        return
    from .local_only_cleanup import begin_check, finish_check

    # Rule 4: the registry as this start found it, before its own changes.
    check = begin_check(coordinator)
    try:
        selection = coordinator.local_selection
        if selection is not None and moves_entries(coordinator):
            # LO-2: only under a way that moves entries between the forms;
            # another feeds the local single entities itself (BA-2).
            from .local_only_heal import heal_registered

            # Entries an earlier version removed or handed over come back
            # first.
            heal_registered(coordinator)
            _remove_registered(coordinator)
    finally:
        finish_check(check)


@callback
def keeps_local_entity(
    coordinator: BoschBuderusDataUpdateCoordinator, path: str
) -> bool:
    """A local-only entity with a reviewed definition stays the entity of its
    reading when the cloud offers the path as well (see ``local_only_pair``).

    True while its entry is registered or its entity is being added, and
    when the local access takes the reading although its entry is not
    registered (``local_only_heal.local_claims``); the cloud then adds no
    sensor of its own for the path and nothing is handed over or removed.
    Never for the read-only local plant view.
    """
    if _plant_view(coordinator) is not None:
        return False
    if getattr(coordinator, "config_entry", None) is None:
        return False
    if not moves_entries(coordinator):
        # LO-1, LO-2 (INV-01): under a way that moves no entry the form of the
        # path decides, also for a reading without a reviewed definition.
        return _scheme(coordinator, path) is Scheme.LOCAL_ONLY
    if reviewed_definition(path) is None:
        # D19, BA-3: an entry in use without a unique successor stays the
        # entity of its reading like a reviewed one (8C-c, rule 7).
        from .local_only_cleanup import KEEP, verdict_for

        return verdict_for(coordinator, path) == KEEP
    if hand_over_open(coordinator, path):
        return True
    from .local_only_heal import local_claims

    return local_claims(coordinator, path)


@callback
def _kept_cloud_paths(
    coordinator: BoschBuderusDataUpdateCoordinator,
) -> frozenset[str]:
    """Cloud paths whose local-only entity stays or comes back: a reviewed
    one, and one in use without a unique successor (D19, 8C-c)."""
    if coordinator.config_entry is None:
        return frozenset()
    return frozenset(
        path for path in coordinator.resources if keeps_local_entity(coordinator, path)
    )


def _scheme(coordinator: BoschBuderusDataUpdateCoordinator, path: str) -> Scheme:
    """LO-1 for a path of this coordinator's gateway (registry and table)."""
    registry = er.async_get(coordinator.hass)
    gateway_id = coordinator.gateway.gateway_id
    return scheme(
        local_registered=registry.async_get_entity_id(
            "sensor", DOMAIN, local_only_unique_id(gateway_id, path)
        )
        is not None,
        resource_registered=registry.async_get_entity_id(
            "sensor", DOMAIN, resource_unique_id(gateway_id, path)
        )
        is not None,
        app_local_only=app_local_only(path),
    )


def _cloud_definition(
    coordinator: BoschBuderusDataUpdateCoordinator, path: str
) -> LocalOnlyDefinition | None:
    """The form of a kept local single entity without a local reading: the
    fixed reviewed one; fed by a cloud of its own (BA-2) or kept in use
    without a unique successor (D19), a generic number from the cloud's
    reading when the path has no reviewed form."""
    if (definition := fixed_definition(path)) is not None:
        return definition
    resource = coordinator.resources.get(path)
    if (
        resource is None
        or reviewed_definition(path) is not None
        or resource.metadata.resource_type not in NUMBER_TYPES
    ):
        return None
    if not cloud_feeds_local_only(coordinator) and not keeps_local_entity(
        coordinator, path
    ):
        return None
    return extended_definition(path, GENERIC)


def extended_definition(
    path: str, kind: str, options: tuple[str, ...] = ()
) -> LocalOnlyDefinition:
    """A documented reading without a reviewed P45 entry; G2: named after the
    specification where its meaning is documented."""
    if (named := named_spec(path)) is not None:
        return named
    return LocalOnlyDefinition(
        re.compile(re.escape(path)),
        "spec",
        kind,
        entity_enabled_by_default(path),
        (resource_name(path, language="de"), resource_name(path, language="en")),
        None,
        options,
    )


def _track_plant_sensors(
    entry: DiscoveryLifecycle,
    coordinator: BoschBuderusDataUpdateCoordinator,
    plant: _LocalPlantView,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """P49b: the local-only sensors of the local plant view.

    The view decides which readings are sensors and only adds to that set.
    Registered entries are never removed here: the view is read-only and
    keeps the registered IDs.
    """
    seen: set[str] = set()

    @callback
    def discover() -> None:
        additions: list[SensorEntity] = [
            BoschBuderusLocalOnlySensor(coordinator, path, definition)
            for path, definition in sorted(plant.local_plant_sensors().items())
            if path not in seen and path not in coordinator.resources
        ]
        seen.update(path for path in plant.local_plant_sensors() if path not in seen)
        if "date" not in seen and seen >= INSTALLATION_DATE_PATHS:
            seen.add("date")
            additions.append(BoschBuderusInstallationDateSensor(coordinator))
        if additions:
            async_add_entities(additions)

    discover()
    entry.async_on_unload(coordinator.async_add_listener(discover))


def _waits_for_names(
    coordinator: BoschBuderusDataUpdateCoordinator,
    path: str,
    definition: LocalOnlyDefinition,
    registered: Collection[str],
) -> bool:
    """DEV-NAME (R3): a new local-only sensor is named only once the facts of
    its name are known: while its source left them open (``names_open``,
    the Open Web API after a wave) it waits without an entity and comes with
    a later pass. A registered one keeps its object (its entity ID is fixed,
    P3); a further heat pump's is named without them (B2, as in
    ``BoschBuderusLocalOnlySensor``)."""
    if path in registered or heat_pump_number(definition, path) is not None:
        return False
    roots: Collection[str] = getattr(coordinator, "names_open", ())
    return waits_for_names(group_path_for(definition, path) or path, roots)


def _registered_paths(
    coordinator: BoschBuderusDataUpdateCoordinator,
) -> frozenset[str]:
    """The paths of the registered local-only sensors of the gateway."""
    entry = coordinator.config_entry
    if entry is None:
        return frozenset()
    prefix = f"{coordinator.gateway.gateway_id}{UNIQUE_ID_PART}"
    registry = er.async_get(coordinator.hass)
    return frozenset(
        "/" + entity.unique_id.removeprefix(prefix).replace(":", "/")
        for entity in er.async_entries_for_config_entry(registry, entry.entry_id)
        if entity.domain == "sensor" and entity.unique_id.startswith(prefix)
    )


def _registered_extended(
    coordinator: BoschBuderusDataUpdateCoordinator,
) -> frozenset[str]:
    """Registered local-only paths without a reviewed entry (4A)."""
    from .local_plant_view import private_path

    return frozenset(
        path
        for path in _registered_paths(coordinator)
        if definition_for(path) is None and not private_path(path)
    )


def _installation_date_registered(
    coordinator: BoschBuderusDataUpdateCoordinator,
) -> bool:
    entry = coordinator.config_entry
    entity_id = er.async_get(coordinator.hass).async_get_entity_id(
        "sensor", DOMAIN, installation_date_unique_id(coordinator.gateway.gateway_id)
    )
    return entry is not None and entity_id is not None


def registered_form(hass: HomeAssistant, gateway_id: str, path: str) -> str | None:
    """C10-b: the form a registered entity of a two-form signal has.

    Enum options mean the on/off form, a temperature class or unit the
    temperature; so a restart never switches the form of the same ID.
    """
    registry = er.async_get(hass)
    entity_id = registry.async_get_entity_id(
        "sensor", DOMAIN, local_only_unique_id(gateway_id, path)
    )
    entry = registry.async_get(entity_id) if entity_id is not None else None
    if entry is None:
        return None
    if (entry.capabilities or {}).get("options"):
        return FLAG
    if entry.original_device_class == SensorDeviceClass.TEMPERATURE or (
        entry.unit_of_measurement
        in (UnitOfTemperature.CELSIUS, UnitOfTemperature.KELVIN)
    ):
        return TEMPERATURE
    return None


def _remove_registered(coordinator: BoschBuderusDataUpdateCoordinator) -> None:
    """At setup: the hand-over 8C-c of the entries of paths the cloud offers.

    8C-c (P49b): the entry of a path the cloud now offers becomes the entry
    of the cloud's sensor when that is unambiguous, so its entity ID, name,
    area and recorded history continue. An entry the integration disabled
    and nobody touched is removed as before; one in use stays (rule 1, D12):
    the entity of its reading, or beside the cloud's sensor when its unit
    does not fit (``local_only_cleanup.hand_over_verdict``). While running,
    ``hand_over_while_running`` applies the same rules. An entry with a
    reviewed local definition is neither handed over nor removed: it stays
    the entity of its reading (``local_only_pair``). Entries of a removed
    local access are never removed here (E16, ``local_only_cleanup``).
    """
    from .local_only_cleanup import HAND_OVER, REMOVE, hand_over_verdict

    entry = coordinator.config_entry
    if entry is None:
        return
    gateway_id = coordinator.gateway.gateway_id
    prefix = f"{gateway_id}{UNIQUE_ID_PART}"
    cloud = {
        local_only_unique_id(gateway_id, path): path for path in coordinator.resources
    }
    hass = coordinator.hass
    registry = er.async_get(hass)
    successors: dict[str, list[_CloudSensor]] | None = None
    for entity in er.async_entries_for_config_entry(registry, entry.entry_id):
        if not (
            entity.domain == "sensor"
            and entity.unique_id.startswith(prefix)
            and entity.unique_id in cloud
        ):
            continue
        path = cloud[entity.unique_id]
        if reviewed_definition(path):
            # The reviewed local-only entity stays; the cloud reading becomes
            # its second source (``local_only_pair``).
            continue
        if successors is None:
            successors = _cloud_sensors(coordinator)
        verdict, successor = hand_over_verdict(hass, registry, entity, successors, path)
        if verdict == HAND_OVER and successor is not None:
            registry.async_update_entity(entity.entity_id, new_unique_id=successor)
            # The stored local unit served only this comparison.
            registry.async_update_entity_options(entity.entity_id, OPTIONS_KEY, None)
        elif verdict == REMOVE:
            registry.async_remove(entity.entity_id)


@callback
def hand_over_while_running(
    coordinator: BoschBuderusDataUpdateCoordinator, paths: Collection[str]
) -> tuple[frozenset[str], asyncio.Future[list[BaseException | None]]] | None:
    """8C-c while running: the cloud now offers these paths.

    Each registered local-only entry of them is handed over to the cloud's
    sensor by the same rules as at setup, so entity ID, name, area and
    recorded history continue; one nobody uses is removed as before. The
    running local-only entity leaves first, so the cloud's sensor can take
    its entity ID. An entry in use without a unique successor is left out:
    it stays the entity of its reading (``keeps_local_entity``) or, when its
    unit does not fit, stays beside the cloud's sensor, which is added at
    once (rule 7). Returns the affected paths and what to wait for before
    their cloud sensors are added; ``None`` when no path is affected.
    """
    entry = getattr(coordinator, "config_entry", None)
    if entry is None:
        return None
    if not moves_entries(coordinator):
        return None  # LO-2: this way never hands an entry over (8C-c)
    hass = coordinator.hass
    gateway_id = coordinator.gateway.gateway_id
    registry = er.async_get(hass)
    running = hass.data.setdefault(_HAND_OVERS, {}).setdefault(
        (entry.entry_id, gateway_id), {}
    )
    from .local_only_cleanup import ASIDE, verdict_for

    # A reviewed local-only entity stays the entity of its reading; so does
    # one in use without a unique successor, and one whose unit does not fit
    # stays beside the cloud's sensor (rule 7, D12).
    paths = [
        path
        for path in paths
        if not keeps_local_entity(coordinator, path)
        and verdict_for(coordinator, path) != ASIDE
    ]
    waiting = {path: running[path] for path in paths if path in running}
    # A local-only entity still being added counts as present: its cloud
    # sensor waits for a later update instead of taking another entity ID.
    pending = _pending_adds(coordinator, paths)
    fresh = frozenset(
        path
        for path in paths
        if path not in running
        and path not in pending
        and registry.async_get_entity_id(
            "sensor", DOMAIN, local_only_unique_id(gateway_id, path)
        )
        is not None
    )
    if fresh:
        task = hass.async_create_task(
            _async_hand_over(coordinator, fresh),
            "home_comfort_local_only_hand_over",
            eager_start=False,
        )
        for path in fresh:
            running[path] = task
            waiting[path] = task

        @callback
        def finished(done: asyncio.Task[None]) -> None:
            for path in fresh:
                if running.get(path) is done:
                    del running[path]

        task.add_done_callback(finished)
    if not waiting and not pending:
        return None
    return frozenset(waiting) | pending, asyncio.gather(
        *set(waiting.values()), return_exceptions=True
    )


@callback
def hand_over_open(coordinator: BoschBuderusDataUpdateCoordinator, path: str) -> bool:
    """The local-only entity of a path is still added, being added or kept.

    After a hand-over its entry is gone (continued by the cloud sensor or
    removed); if it is still there, the hand-over failed or was skipped and
    the cloud sensor must not take another entity ID now. An entry whose
    unit does not fit stays beside the cloud's sensor (rule 7): not open.
    """
    from .local_only_cleanup import ASIDE, verdict_for

    registry = er.async_get(coordinator.hass)
    unique_id = local_only_unique_id(coordinator.gateway.gateway_id, path)
    if registry.async_get_entity_id("sensor", DOMAIN, unique_id) is not None:
        return verdict_for(coordinator, path) != ASIDE
    return path in _pending_adds(coordinator, (path,))


def _adds_key(coordinator: BoschBuderusDataUpdateCoordinator) -> tuple[str | None, str]:
    entry = getattr(coordinator, "config_entry", None)
    return (
        entry.entry_id if entry is not None else None,
        coordinator.gateway.gateway_id,
    )


@callback
def _note_pending_adds(
    coordinator: BoschBuderusDataUpdateCoordinator, paths: Collection[str]
) -> None:
    pending = coordinator.hass.data.setdefault(_PENDING_ADDS, {}).setdefault(
        _adds_key(coordinator), {}
    )
    now = monotonic()
    for path in paths:
        pending[path] = now


@callback
def _pending_adds(
    coordinator: BoschBuderusDataUpdateCoordinator, paths: Collection[str]
) -> frozenset[str]:
    """Paths whose local-only entity was handed to Home Assistant recently
    and is neither added nor registered as disabled yet."""
    from homeassistant.helpers.entity_platform import async_get_platforms

    pending = coordinator.hass.data.get(_PENDING_ADDS, {}).get(_adds_key(coordinator))
    if not pending:
        return frozenset()
    registry = er.async_get(coordinator.hass)
    now = monotonic()
    result = set()
    for path in paths:
        since = pending.get(path)
        if since is None:
            continue
        entity_id = registry.async_get_entity_id(
            "sensor", DOMAIN, local_only_unique_id(coordinator.gateway.gateway_id, path)
        )
        entry = registry.async_get(entity_id) if entity_id is not None else None
        added = entity_id is not None and any(
            platform.domain == "sensor" and entity_id in platform.entities
            for platform in async_get_platforms(coordinator.hass, DOMAIN)
        )
        if (
            not 0 <= now - since <= PENDING_ADD_SECONDS
            or added
            or (entry is not None and entry.disabled_by is not None)
        ):
            del pending[path]  # added, never added (disabled) or given up
            continue
        result.add(path)
    return frozenset(result)


async def _async_hand_over(
    coordinator: BoschBuderusDataUpdateCoordinator, paths: frozenset[str]
) -> None:
    from homeassistant.helpers.entity_platform import async_get_platforms

    from .local_only_cleanup import HAND_OVER, REMOVE, hand_over_verdict

    hass = coordinator.hass
    registry = er.async_get(hass)
    gateway_id = coordinator.gateway.gateway_id
    successors = _cloud_sensors(coordinator)
    for path in sorted(paths):
        unique_id = local_only_unique_id(gateway_id, path)
        entity_id = registry.async_get_entity_id("sensor", DOMAIN, unique_id)
        entity = registry.async_get(entity_id) if entity_id is not None else None
        if entity_id is None or entity is None:
            continue
        verdict, successor = hand_over_verdict(hass, registry, entity, successors, path)
        if verdict not in (HAND_OVER, REMOVE):
            # Rule 1 (D12): an entry in use is never removed, nor its object.
            continue
        for platform in async_get_platforms(hass, DOMAIN):
            if platform.domain == "sensor" and (
                current := platform.entities.get(entity_id)
            ):
                # Leaves the registry entry untouched.
                await current.async_remove(force_remove=True)
        if registry.async_get_entity_id("sensor", DOMAIN, unique_id) != entity_id:
            continue  # changed meanwhile (for example removed by the user)
        if (
            successor is not None
            and registry.async_get_entity_id("sensor", DOMAIN, successor) is None
        ):
            registry.async_update_entity(entity_id, new_unique_id=successor)
            # The stored local unit served only this comparison.
            registry.async_update_entity_options(entity_id, OPTIONS_KEY, None)
        elif verdict == REMOVE:
            registry.async_remove(entity_id)


@dataclass(frozen=True, slots=True)
class _CloudSensor:
    unique_id: str
    native_unit: str | None
    state_class: str | None


def _cloud_sensors(
    coordinator: BoschBuderusDataUpdateCoordinator,
) -> dict[str, list[_CloudSensor]]:
    """Unique ID, native unit and state class of the cloud's sensors, by path."""
    from .sensor import build_sensor_descriptions, sensor_unique_suffix

    result: dict[str, list[_CloudSensor]] = {}
    for description in build_sensor_descriptions(coordinator.resources):
        result.setdefault(description.resource_path, []).append(
            _CloudSensor(
                f"{coordinator.gateway.gateway_id}:{sensor_unique_suffix(description)}",
                description.native_unit_of_measurement,
                _text(description.state_class),
            )
        )
    return result


def _text(value: object) -> str | None:
    return None if value is None else str(value)


def _unit(unit: str | None) -> str | None:
    from .unit_contracts import TEMPERATURE_UNITS, canonical_unit

    return TEMPERATURE_UNITS.get(unit or "", canonical_unit(unit))


def _successor(
    registry: er.EntityRegistry,
    entity: er.RegistryEntry,
    successors: Mapping[str, list[_CloudSensor]],
    path: str,
) -> str | None:
    """The cloud sensor's unique ID if it may continue this entry (8C-c).

    Native units are compared, never displayed ones: a unit chosen in Home
    Assistant or by the unit system does not matter. Without a stored native
    unit the entry is not handed over. A state class must stay the same, so
    long-term statistics are never orphaned; a reading without one (and so
    without statistics) may gain the cloud's.
    """
    candidates = successors.get(path, [])
    if len(candidates) != 1:
        return None  # none or several sensors for this reading: ambiguous
    cloud = candidates[0]
    stored: Mapping[str, object] = entity.options.get(OPTIONS_KEY) or {}
    statistics = _text((entity.capabilities or {}).get("state_class"))
    if (
        registry.async_get_entity_id("sensor", DOMAIN, cloud.unique_id) is not None
        or entity.disabled_by is er.RegistryEntryDisabler.INTEGRATION
        or NATIVE_UNIT not in stored
        or _unit(_text(stored[NATIVE_UNIT])) != _unit(cloud.native_unit)
        or (statistics is not None and statistics != cloud.state_class)
    ):
        return None
    return cloud.unique_id
