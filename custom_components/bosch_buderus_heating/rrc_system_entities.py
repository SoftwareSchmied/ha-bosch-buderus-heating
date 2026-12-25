"""RRC 2.0 entities: system status, maintenance, sensors, energy.

Owned by work package W5. ``rrc_platforms.track`` calls the tracker of each
platform listed in ``TRACKERS`` once per coordinator; see
``docs/dev/rrc-packages.md``.

CT-F02 to CT-F04: read-only entities of the system leaves of an RRC 2.0 room
controller, each only when its resource exists in the expected shape and is
not reported unavailable (P41). Units are taken from the metadata, never
guessed (P10): the pressure needs ``bar``, the humidity ``%``, a temperature
``C``. All of them are expected, untested on a CT200; the paths and types
were seen on a TC100.2. The sensor tracker also starts the energy history
import (``rrc_energy_statistics``), once the controller is recognised.

The service values (``rrc_service_values``) add how the heat generator is
connected, the states of the status icons, the bus connection, the
hybrid values and the modulation list (L-22: the modulation in % and the
eco value, each unknown while its entry is unreadable); all of them are
expected, untested on a real installation.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from types import MappingProxyType
from typing import TYPE_CHECKING, Final, Literal

from homeassistant.components.binary_sensor import (
    BinarySensorEntity,
    BinarySensorEntityDescription,
)
from homeassistant.components.number import NumberMode
from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.const import (
    PERCENTAGE,
    EntityCategory,
    Platform,
    UnitOfPressure,
    UnitOfTemperature,
)
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from . import rrc_contracts, rrc_energy_statistics, rrc_service_values
from .control import track_rrc_entities
from .coordinator import BoschBuderusDataUpdateCoordinator
from .device import device_info_for_resource
from .entity_keys import semantic_key as _semantic_key
from .number import BoschBuderusNumber, BoschBuderusNumberEntityDescription
from .number_temperature import temperature_device_class
from .numbers import finite_number as _number
from .platform_scope import DiscoveryLifecycle
from .pointt import Resource
from .rrc_contract_system import (
    BLOCKING_ERROR,
    CAUSE_CODE,
    DISPLAY_CODE,
    INDOOR_AIR,
    INDOOR_BOARD,
    INDOOR_CHIP,
    INDOOR_HUMIDITY,
    LOCKING_ERROR,
    MAINTENANCE_REQUEST,
    REFILL_NEEDED,
    SYSTEM_OFFSET,
    SYSTEM_OFFSET_POLICY,
    SYSTEM_PRESSURE,
    UPDATE_STATE,
)
from .rrc_platforms import Tracker
from .unit_contracts import TEMPERATURE_UNITS, canonical_unit
from .write_policies import ControlContext
from .writes import assess_control

if TYPE_CHECKING:
    from homeassistant.components.binary_sensor.const import BinarySensorDeviceClass
else:
    # As in binary_sensor.py: older releases define it in the platform module.
    from homeassistant.components.binary_sensor import BinarySensorDeviceClass

PRESSURE_RANGE: Final = "/heatSources/systemPressureRange"
_TRUE: Final = frozenset({"true", "on"})
_FALSE: Final = frozenset({"false", "off"})
_MAX_TEXT = 32

type ValueKind = Literal[
    "text",
    "code",
    "measurement",
    "pressure_status",
    "appliance_connection",
    "ems_connection",
    "compressor_status",
    "smart_grid_mode",
    "hot_water_state",
    "modulation_entry",
]


@dataclass(frozen=True, kw_only=True)
class SystemSensorDescription(SensorEntityDescription):
    """One read-only system sensor of an RRC controller."""

    resource_path: str
    kind: ValueKind
    # The metadata units this sensor accepts (casefolded); empty: any.
    units: frozenset[str] = frozenset()
    role: str = "value"
    # A ``"true"``/``"false"`` reading belongs to a problem flag instead.
    flags_elsewhere: bool = False
    # S-22: a missing or empty unit counts as the first accepted unit (°C);
    # another unit stays refused.
    unit_optional: bool = False
    # L-22: the position in a list value (``modulation_entry``).
    entry: int = 0


@dataclass(frozen=True, kw_only=True)
class SystemProblemDescription(BinarySensorEntityDescription):
    """One problem flag of an RRC controller (``"true"``/``"false"``)."""

    resource_path: str
    role: str = "problem"


# The kinds whose sensor stays available with a reading it cannot map.
_UNKNOWN_WHEN_UNMAPPED: Final = frozenset(
    {
        "ems_connection",
        "compressor_status",
        "smart_grid_mode",
        "hot_water_state",
        "modulation_entry",
    }
)


def _sensor(
    path: str,
    key: str,
    kind: ValueKind,
    *,
    units: frozenset[str] = frozenset(),
    enabled: bool = True,
    category: EntityCategory | None = EntityCategory.DIAGNOSTIC,
    **extra: object,
) -> SystemSensorDescription:
    return SystemSensorDescription(
        key=key,
        translation_key=key,
        resource_path=path,
        kind=kind,
        units=units,
        entity_registry_enabled_default=enabled,
        entity_category=category,
        **extra,  # type: ignore[arg-type]
    )


_CELSIUS = frozenset({"c", "°c"})
# A value outside these fixed states still gets its entity, as unknown.
_UNKNOWN_SHOWN = frozenset({"smart_grid_mode"})
PRESSURE: Final = _sensor(
    SYSTEM_PRESSURE,
    "rrc_system_pressure",
    "measurement",
    units=frozenset({"bar"}),
    category=None,
    native_unit_of_measurement=UnitOfPressure.BAR,
    device_class=SensorDeviceClass.PRESSURE,
    state_class=SensorStateClass.MEASUREMENT,
    suggested_display_precision=1,
)
SENSORS: Final[tuple[SystemSensorDescription, ...]] = (
    _sensor(DISPLAY_CODE, "rrc_display_code", "text", icon="mdi:alert-circle-outline"),
    _sensor(CAUSE_CODE, "rrc_cause_code", "code", icon="mdi:numeric"),
    _sensor(
        MAINTENANCE_REQUEST,
        "rrc_maintenance_request",
        "text",
        enabled=False,
        icon="mdi:wrench-clock",
        flags_elsewhere=True,
    ),
    PRESSURE,
    _sensor(
        INDOOR_HUMIDITY,
        "rrc_indoor_humidity",
        "measurement",
        units=frozenset({"%"}),
        category=None,
        native_unit_of_measurement=PERCENTAGE,
        device_class=SensorDeviceClass.HUMIDITY,
        state_class=SensorStateClass.MEASUREMENT,
    ),
    *(
        _sensor(
            path,
            key,
            "measurement",
            units=_CELSIUS,
            enabled=False,
            native_unit_of_measurement=UnitOfTemperature.CELSIUS,
            device_class=SensorDeviceClass.TEMPERATURE,
            state_class=SensorStateClass.MEASUREMENT,
        )
        for path, key in (
            (INDOOR_AIR, "rrc_indoor_air_temperature"),
            (INDOOR_CHIP, "rrc_indoor_chip_temperature"),
            (INDOOR_BOARD, "rrc_indoor_board_temperature"),
        )
    ),
    _sensor(
        UPDATE_STATE,
        "rrc_update_state",
        "text",
        enabled=False,
        icon="mdi:update",
    ),
)
# L-25: the bus connection and, on a hybrid system, its service values; all
# diagnostic and disabled. A text outside the known states shows as it is.
SERVICE_SENSORS: Final[tuple[SystemSensorDescription, ...]] = (
    _sensor(
        rrc_service_values.EMS_CONNECTION_TYPE,
        "rrc_ems_connection_type",
        "ems_connection",
        enabled=False,
        icon="mdi:lan-connect",
    ),
    _sensor(
        rrc_service_values.HYBRID_COMPRESSOR_STATUS,
        "rrc_hybrid_compressor_status",
        "compressor_status",
        enabled=False,
        icon="mdi:heat-pump-outline",
    ),
    _sensor(
        rrc_service_values.HYBRID_MAX_SUPPLY_TEMPERATURE,
        "rrc_hybrid_max_supply_temperature",
        "measurement",
        units=_CELSIUS,
        unit_optional=True,
        enabled=False,
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
        device_class=SensorDeviceClass.TEMPERATURE,
        state_class=SensorStateClass.MEASUREMENT,
    ),
    _sensor(
        rrc_service_values.HYBRID_SMART_GRID_MODE,
        "smart_grid_mode",
        "smart_grid_mode",
        enabled=False,
        device_class=SensorDeviceClass.ENUM,
        options=list(rrc_service_values.SMART_GRID_MODES),
        icon="mdi:transmission-tower",
    ),
    # L-22: the two entries of the modulation list, disabled; the eco value
    # without a unit (none is reported for it).
    _sensor(
        rrc_service_values.HEAT_SOURCE_MODULATION,
        "rrc_heat_source_modulation",
        "modulation_entry",
        entry=rrc_service_values.MODULATION_PERCENT,
        role="percent",
        enabled=False,
        native_unit_of_measurement=PERCENTAGE,
        state_class=SensorStateClass.MEASUREMENT,
        icon="mdi:gauge",
    ),
    _sensor(
        rrc_service_values.HEAT_SOURCE_MODULATION,
        "rrc_heat_source_eco_value",
        "modulation_entry",
        entry=rrc_service_values.MODULATION_ECO,
        role="eco",
        enabled=False,
        state_class=SensorStateClass.MEASUREMENT,
        icon="mdi:leaf",
    ),
)
# L-04: how the heat generator is connected; on every room controller, as
# the controller without a component list shows EMS. Unavailable while the
# component list is not read.
APPLIANCE_CONNECTION: Final = _sensor(
    rrc_service_values.SYSTEM_INFO,
    "rrc_appliance_connection",
    "appliance_connection",
    enabled=False,
    device_class=SensorDeviceClass.ENUM,
    options=list(rrc_service_values.CONNECTIONS),
    role="appliance_connection",
    icon="mdi:connection",
)
# The derived pressure status, only with the plant's own pressure limits.
PRESSURE_STATUS: Final = _sensor(
    SYSTEM_PRESSURE,
    "pressure_status",
    "pressure_status",
    units=frozenset({"bar"}),
    category=None,
    device_class=SensorDeviceClass.ENUM,
    role="status",
)


@dataclass(frozen=True, kw_only=True)
class IconStateDescription(BinarySensorEntityDescription):
    """L-24: one state the status icons of the controller show."""

    resource_path: str
    state: str
    role: str


ICON_SENSORS: Final[tuple[IconStateDescription, ...]] = tuple(
    IconStateDescription(
        key=key,
        translation_key=key,
        resource_path=rrc_service_values.UI_ICONS,
        state=state,
        role=state,
        device_class=BinarySensorDeviceClass.RUNNING,
        icon=icon,
    )
    for state, key, icon in (
        ("heating", "rrc_heating_active", "mdi:radiator"),
        ("hot_water", "rrc_hot_water_active", "mdi:water-boiler"),
        ("electric_heater", "rrc_electric_heater_active", "mdi:heating-coil"),
    )
)


def _problem(path: str, key: str) -> SystemProblemDescription:
    return SystemProblemDescription(
        key=key,
        translation_key=key,
        resource_path=path,
        device_class=BinarySensorDeviceClass.PROBLEM,
    )


PROBLEMS: Final[tuple[SystemProblemDescription, ...]] = (
    _problem(LOCKING_ERROR, "rrc_locking_error"),
    _problem(BLOCKING_ERROR, "rrc_blocking_error"),
    _problem(MAINTENANCE_REQUEST, "rrc_maintenance_due"),
    _problem(REFILL_NEEDED, "rrc_refill_needed"),
)


# ------------------------------------------------------------------ values
def flag(value: object) -> bool | None:
    """``"true"``/``"false"`` (also a JSON boolean); anything else None."""
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        text = value.strip().casefold()
        if text in _TRUE:
            return True
        if text in _FALSE:
            return False
    return None


def _unit_fits(description: SystemSensorDescription, resource: Resource) -> bool:
    """The reported unit in any spelling the shared aliases know ("°C",
    "C", "ºC", "degC", "Celsius")."""
    if not description.units:
        return True
    unit = resource.metadata.unit
    if not isinstance(unit, str) or not unit.strip():
        return description.unit_optional
    # The listed spellings in any letter case; a temperature in every
    # spelling of the shared unit table ("Celsius", "ºC").
    text = unit.strip()
    if (canonical_unit(text) or text).casefold() in description.units:
        return True
    return canonical_unit(text) in {canonical_unit(item) for item in description.units}


def sensor_value(
    description: SystemSensorDescription, resource: Resource
) -> str | float | int | None:
    """The state of a sensor for one reading; None for an unexpected shape."""
    value = resource.value
    if not _usable(resource):
        return None
    if description.kind == "text":
        if not isinstance(value, str) or (
            description.flags_elsewhere and flag(value) is not None
        ):
            return None
        text = value.strip()
        return text[:_MAX_TEXT] if text else None
    if description.kind == "appliance_connection":
        return rrc_service_values.appliance_connection(resource)
    if description.kind == "ems_connection":
        return rrc_service_values.ems_connection(resource)
    if description.kind == "compressor_status":
        return rrc_service_values.compressor_status(resource)
    if description.kind == "smart_grid_mode":
        return rrc_service_values.smart_grid_mode(resource)
    if description.kind == "hot_water_state":
        return rrc_service_values.appliance_hot_water_state(resource)
    if description.kind == "modulation_entry":
        return rrc_service_values.modulation_entry(resource, description.entry)
    if description.kind == "code":
        number = _number(value)
        if number is None or number < 0 or not number.is_integer():
            return None
        return int(number)
    number = _number(value)
    if number is None or not _unit_fits(description, resource):
        return None
    if not _inside_limits(number, resource):
        return None
    return number


def _inside_limits(number: float, resource: Resource) -> bool:
    """A value beyond the limits the controller reports is its placeholder.

    A boiler without a pressure sensor answers 25.5 (the "no value" byte)
    although it reports 25.0 as the maximum, the same rule as the generic
    sensors.
    """
    metadata = resource.metadata
    return (metadata.minimum is None or number >= metadata.minimum) and (
        metadata.maximum is None or number <= metadata.maximum
    )


def _usable(resource: Resource) -> bool:
    """P41: a resource the controller reports unavailable or unused (the
    controller keeps a placeholder there) gets no entity and no state."""
    metadata = resource.metadata
    return metadata.available is not False and metadata.used is not False


def _pressure_limits(resources: Mapping[str, Resource]) -> object | None:
    """The plant's validated pressure limits (as the generic status)."""
    from .sensor import _pressure_limits as limits

    pressure_range = resources.get(PRESSURE_RANGE)
    return limits(pressure_range) if pressure_range is not None else None


def build_sensors(
    resources: Mapping[str, Resource], _context: ControlContext
) -> tuple[SystemSensorDescription, ...]:
    """The system sensors whose resource exists in the expected shape."""
    descriptions: list[SystemSensorDescription] = [APPLIANCE_CONNECTION]
    for description in (*SENSORS, *SERVICE_SENSORS):
        resource = resources.get(description.resource_path)
        if resource is None or not _usable(resource):
            continue
        if description.kind == "modulation_entry":
            # L-22: both entities once the list is read; an unreadable
            # entry is unknown.
            if not rrc_service_values.is_modulation_list(resource):
                continue
        elif (
            sensor_value(description, resource) is None
            and description.kind not in _UNKNOWN_SHOWN
        ):
            continue
        descriptions.append(description)
    pressure = resources.get(SYSTEM_PRESSURE)
    if (
        pressure is not None
        and _usable(pressure)
        and sensor_value(PRESSURE, pressure) is not None
        and _pressure_limits(resources) is not None
    ):
        descriptions.append(PRESSURE_STATUS)
    return tuple(descriptions)


def build_icon_states(
    resources: Mapping[str, Resource], _context: ControlContext
) -> tuple[IconStateDescription, ...]:
    """L-24: the three states once the status icons were read."""
    resource = resources.get(rrc_service_values.UI_ICONS)
    return ICON_SENSORS if resource is not None and _usable(resource) else ()


def build_problems(
    resources: Mapping[str, Resource], _context: ControlContext
) -> tuple[SystemProblemDescription, ...]:
    """The problem flags whose resource reads ``"true"`` or ``"false"``."""
    return tuple(
        description
        for description in PROBLEMS
        if (resource := resources.get(description.resource_path)) is not None
        and _usable(resource)
        and flag(resource.value) is not None
    )


# ---------------------------------------------------------------- entities
class _SystemEntity(CoordinatorEntity[BoschBuderusDataUpdateCoordinator]):
    """A read-only entity of one system resource."""

    _attr_has_entity_name = True
    resource_path: str

    def __init__(
        self,
        coordinator: BoschBuderusDataUpdateCoordinator,
        path: str,
        role: str,
    ) -> None:
        super().__init__(coordinator)
        self.resource_path = path
        self._attr_unique_id = (
            f"{coordinator.gateway.gateway_id}:"
            f"{path.lstrip('/').replace('/', ':')}:{role}"
        )

    def _resource(self, path: str | None = None) -> Resource | None:
        snapshot = self.coordinator.display_snapshot(path or self.resource_path)
        if snapshot is None or not snapshot.available:
            return None
        resource = snapshot.resource
        return resource if _usable(resource) else None

    @property
    def device_info(self) -> DeviceInfo:
        return device_info_for_resource(self.coordinator, self.resource_path)


class RrcSystemSensor(_SystemEntity, SensorEntity):
    """A system sensor of an RRC controller."""

    entity_description: SystemSensorDescription

    def __init__(
        self,
        coordinator: BoschBuderusDataUpdateCoordinator,
        description: SystemSensorDescription,
    ) -> None:
        super().__init__(coordinator, description.resource_path, description.role)
        self.entity_description = description
        if description.kind == "pressure_status":
            from .sensor import _PRESSURE_STATUS_OPTIONS

            self._attr_options = list(_PRESSURE_STATUS_OPTIONS)

    @property
    def available(self) -> bool:
        if self.entity_description.kind in _UNKNOWN_WHEN_UNMAPPED:
            # L-25: a reading outside the known values is unknown, not gone.
            return self._resource() is not None
        return self.native_value is not None

    @property
    def native_value(self) -> str | float | int | None:
        resource = self._resource()
        if resource is None:
            return None
        description = self.entity_description
        if description.kind != "pressure_status":
            return sensor_value(description, resource)
        from .sensor import _pressure_limits, _pressure_status

        pressure = sensor_value(PRESSURE, resource)
        range_resource = self._resource(PRESSURE_RANGE)
        limits = (
            _pressure_limits(range_resource) if range_resource is not None else None
        )
        if not isinstance(pressure, float) or limits is None:
            return None
        return _pressure_status(pressure, limits)


class RrcApplianceConnectionSensor(RrcSystemSensor):
    """L-04: how the heat generator is connected (EMS, OpenTherm, IRTS,
    on/off or a heat interface unit) and, as an attribute, the appliance.

    Only the token and the type number of the component list are read. A
    list the controller reports unavailable or unused counts as empty (EMS).
    """

    def _component_list(self) -> Resource | None:
        snapshot = self.coordinator.display_snapshot(self.resource_path)
        if snapshot is None or not snapshot.available:
            return None
        return snapshot.resource

    def _reading(self, path: str) -> Resource | None:
        snapshot = self.coordinator.display_snapshot(path)
        return (
            snapshot.resource if snapshot is not None and snapshot.available else None
        )

    @property
    def native_value(self) -> str | None:
        return rrc_service_values.appliance_connection(self._component_list())

    @property
    def extra_state_attributes(self) -> dict[str, object] | None:
        connection = self.native_value
        if connection is None:
            return None
        return {
            "appliance": rrc_service_values.appliance(
                connection,
                self._reading(rrc_service_values.HEAT_SOURCE_INFO),
                self._reading(rrc_service_values.HEAT_SOURCE_TYPE),
            )
        }


def _system_sensor(
    coordinator: BoschBuderusDataUpdateCoordinator,
    description: SystemSensorDescription,
) -> RrcSystemSensor:
    if description.kind == "appliance_connection":
        return RrcApplianceConnectionSensor(coordinator, description)
    return RrcSystemSensor(coordinator, description)


class RrcIconState(_SystemEntity, BinarySensorEntity):
    """L-24: heating, hot water or the electric heater from the status
    icons; unknown when the list shows neither state or is not valid. The
    heating state carries the known icons as an attribute."""

    entity_description: IconStateDescription

    def __init__(
        self,
        coordinator: BoschBuderusDataUpdateCoordinator,
        description: IconStateDescription,
    ) -> None:
        super().__init__(coordinator, description.resource_path, description.role)
        self.entity_description = description

    def _icons(self) -> tuple[str, ...] | None:
        return rrc_service_values.icon_list(self._resource())

    @property
    def available(self) -> bool:
        return self._resource() is not None

    @property
    def is_on(self) -> bool | None:
        return rrc_service_values.icon_state(
            self._icons(), self.entity_description.state
        )

    @property
    def extra_state_attributes(self) -> dict[str, object] | None:
        if self.entity_description.state != "heating":
            return None
        icons = self._icons()
        if icons is None:
            return None
        return {"icons": list(rrc_service_values.known_icons(icons))}


class RrcSystemProblem(_SystemEntity, BinarySensorEntity):
    """A problem flag of an RRC controller; unknown values stay unknown."""

    entity_description: SystemProblemDescription

    def __init__(
        self,
        coordinator: BoschBuderusDataUpdateCoordinator,
        description: SystemProblemDescription,
    ) -> None:
        super().__init__(coordinator, description.resource_path, description.role)
        self.entity_description = description

    @property
    def available(self) -> bool:
        return self._resource() is not None

    @property
    def is_on(self) -> bool | None:
        resource = self._resource()
        return flag(resource.value) if resource is not None else None


# ---------------------------------------------------------------- trackers
def _track_sensors(
    entry: DiscoveryLifecycle,
    coordinator: BoschBuderusDataUpdateCoordinator,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    started = False

    def build(
        resources: Mapping[str, Resource], context: ControlContext
    ) -> tuple[SystemSensorDescription, ...]:
        nonlocal started
        if not started:
            # CT-G05: only for a recognised controller (S11); once.
            started = True
            rrc_energy_statistics.track(entry.async_on_unload, coordinator)
        return build_sensors(resources, context)

    track_rrc_entities(entry, coordinator, async_add_entities, build, _system_sensor)


def _track_problems(
    entry: DiscoveryLifecycle,
    coordinator: BoschBuderusDataUpdateCoordinator,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    track_rrc_entities(
        entry, coordinator, async_add_entities, build_problems, RrcSystemProblem
    )
    track_rrc_entities(
        entry, coordinator, async_add_entities, build_icon_states, RrcIconState
    )


def build_offset_numbers(
    resources: Mapping[str, Resource], context: ControlContext
) -> tuple[BoschBuderusNumberEntityDescription, ...]:
    """P12.5: the controller's temperature offset, only while the controller
    reports it writable with limits in °C or K (S3); disabled by default."""
    resource = resources.get(SYSTEM_OFFSET)
    if resource is None:
        return ()
    assessment = assess_control(resource, context)
    minimum, maximum = resource.metadata.minimum, resource.metadata.maximum
    if (
        assessment.policy is not SYSTEM_OFFSET_POLICY
        or not assessment.eligible
        or minimum is None
        or maximum is None
    ):
        return ()
    unit = TEMPERATURE_UNITS.get(resource.metadata.unit or "")
    return (
        BoschBuderusNumberEntityDescription(
            key=_semantic_key(SYSTEM_OFFSET, None),
            name=rrc_contracts.name(SYSTEM_OFFSET, "de"),
            resource_path=SYSTEM_OFFSET,
            write_policy=SYSTEM_OFFSET_POLICY,
            native_min_value=minimum,
            native_max_value=maximum,
            native_step=assessment.ui_step,
            native_unit_of_measurement=unit,
            # An offset is a temperature difference, never an absolute one.
            device_class=temperature_device_class(unit, delta=True),
            mode=NumberMode.BOX,
            icon=rrc_contracts.icon(SYSTEM_OFFSET),
            entity_category=EntityCategory.CONFIG,
            translation_key=rrc_contracts.entity_key(
                SYSTEM_OFFSET, Platform.NUMBER.value
            ),
            entity_registry_enabled_default=SYSTEM_OFFSET_POLICY.enabled_by_default,
        ),
    )


def _track_numbers(
    entry: DiscoveryLifecycle,
    coordinator: BoschBuderusDataUpdateCoordinator,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    track_rrc_entities(
        entry,
        coordinator,
        async_add_entities,
        build_offset_numbers,
        BoschBuderusNumber,
    )


TRACKERS: Mapping[Platform, Tracker] = MappingProxyType(
    {
        Platform.SENSOR: _track_sensors,
        Platform.BINARY_SENSOR: _track_problems,
        Platform.NUMBER: _track_numbers,
    }
)
