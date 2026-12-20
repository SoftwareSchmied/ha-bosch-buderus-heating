"""The weekly programs of an air conditioner on a PointT gateway as sensors.

One enum sensor per program the unit reports and the integration reads
(``program1`` and ``program2``, the two the apps show, RAC-D16): the
operation mode the program sets now, its switch points and limits as
attributes. It is the target of the action ``set_switch_points``; the same
program can be changed in the options dialog. Like the heating programs it
is enabled when first created if the unit reports the program as writable,
otherwise disabled; an existing entity keeps its setting. Expected, untested
on a real installation. The sensors of programs 3 to 9 an earlier version
created are removed once (``remove_retired_programs``).
"""

from __future__ import annotations

import logging
from collections.abc import Iterable
from dataclasses import dataclass
from functools import partial
from typing import Any, Final

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
)
from homeassistant.core import callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.util import dt as dt_util

from .aircon import AirconCoordinator, program_path
from .aircon_entity import AirconEntity, option_key, track_aircon_entities
from .aircon_policies import PROGRAM_IDS, READ_PROGRAM_IDS
from .aircon_program_rules import MODES, OFF, Setting, parse_setting
from .const import DOMAIN
from .platform_scope import PlatformScope
from .switch_program_edit import edit_issue
from .switch_programs import DAYS, SwitchProgramAssessment, assess_switch_program

_LOGGER = logging.getLogger(__name__)

# The enum options: ``off`` and the modes as Home Assistant options.
STATES: Final = (OFF, *(option_key(mode) for mode in MODES))
# #187: the programs earlier versions read and this one no longer reads.
RETIRED_PROGRAMS: Final = tuple(sorted(PROGRAM_IDS.difference(READ_PROGRAM_IDS)))


def program_key(path: str) -> str:
    """The key of a program sensor; its unique ID is ``<gateway>:<key>``."""
    return path.strip("/").replace("/", ":")


@dataclass(frozen=True, kw_only=True)
class AirconProgramDescription(SensorEntityDescription):
    """A program sensor; ``value_kind`` marks it as a target of the action."""

    resource_path: str
    value_kind: str = "switch_program"


class AirconProgramSensor(AirconEntity, SensorEntity):
    """The mode a weekly program of the unit sets now."""

    _attr_translation_key = "aircon_switch_program"
    _attr_device_class = SensorDeviceClass.ENUM
    # The program can be long; it stays out of the recorder.
    _unrecorded_attributes = frozenset({"switch_points"})
    entity_description: AirconProgramDescription

    def __init__(self, coordinator: AirconCoordinator, path: str) -> None:
        super().__init__(coordinator, program_key(path))
        self.entity_description = AirconProgramDescription(key=path, resource_path=path)
        self._attr_translation_placeholders = {"number": path[-1]}
        self._attr_options = list(STATES)
        # A writable program is a target of the action, as on the heating
        # circuits; only the first creation uses it.
        resource = coordinator.resource(path)
        self._attr_entity_registry_enabled_default = (
            resource is not None and resource.metadata.writable
        )

    def _assessment(self) -> SwitchProgramAssessment | None:
        resource = self.coordinator.resource(self.entity_description.resource_path)
        if resource is None:
            return None
        assessment = assess_switch_program(resource)
        return assessment if assessment.supported else None

    @property
    def available(self) -> bool:
        return super().available and self._assessment() is not None

    def _now_setting(self) -> Setting | None:
        assessment = self._assessment()
        if assessment is None:
            return None
        now = dt_util.now()
        level = assessment.active_level(now.weekday(), now.hour * 60 + now.minute)
        # Before the first point of a day the unit is off.
        return parse_setting(level if level is not None else OFF)

    @property
    def native_value(self) -> str | None:
        setting = self._now_setting()
        return None if setting is None else option_key(setting.mode)

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        assessment = self._assessment()
        if assessment is None:
            return None
        schedule = assessment.schedule()
        setting = self._now_setting()
        resource = self.coordinator.resource(self.entity_description.resource_path)
        assert resource is not None
        issue = edit_issue(resource, self.coordinator.program_readings())
        return {
            "switch_points": {day: schedule[day] for day in DAYS if day in schedule},
            "program_mode": "aircon",
            "active": self.coordinator.program_active(
                self.entity_description.resource_path
            ),
            "temperature": setting.temperature if setting is not None else None,
            "fan_speed": setting.fan if setting is not None else None,
            "editable": issue is None,
        }


def _programs(
    coordinator: AirconCoordinator,
) -> Iterable[tuple[str, partial[AirconProgramSensor]]]:
    for path in coordinator.program_paths():
        resource = coordinator.resource(path)
        if resource is not None and assess_switch_program(resource).supported:
            yield path, partial(AirconProgramSensor, coordinator, path)


@callback
def remove_retired_programs(scope: PlatformScope) -> int:
    """#187: remove the sensors of programs 3 to 9 an earlier version created.

    The integration reads only program 1 and program 2, like the apps
    (RAC-D16), so these sensors stayed unavailable. Only the program sensor
    entries of this integration, config entry and gateway, found by their
    unique ID, only for a program the unit does not provide now, and never
    one the user customised: a name, icon, area, label, a switch-off or
    hiding of their own (the integration's rule for entries it removes) or
    an entity ID set in Home Assistant. Those stay as they are. Returns the
    number of entries removed.
    """
    from . import _user_customised
    from .given_entity_ids import entity_id_given

    removed = 0
    for coordinator in scope.aircons:
        entry = coordinator.config_entry
        if entry is None or coordinator.data is None:
            # No first data yet (its first refresh failed): which programs
            # the unit provides is not known; the others are still cleaned.
            continue
        hass = coordinator.hass
        registry = er.async_get(hass)
        gateway_id = coordinator.gateway.gateway_id
        for program in RETIRED_PROGRAMS:
            path = program_path(program)
            if path in coordinator.data.resources:
                continue  # provided after all: the sensor stays
            entity_id = registry.async_get_entity_id(
                "sensor", DOMAIN, f"{gateway_id}:{program_key(path)}"
            )
            found = registry.async_get(entity_id) if entity_id is not None else None
            if (
                found is None
                or found.config_entry_id != entry.entry_id
                or _user_customised(found)
                or not entity_id_given(hass, registry, found)
            ):
                continue
            registry.async_remove(found.entity_id)
            removed += 1
    if removed:
        _LOGGER.info(
            "Removed %d air conditioner schedule sensors of programs 3 to 9; "
            "only program 1 and program 2 are read, like in the apps",
            removed,
        )
    return removed


def track_aircon_program_sensors(
    scope: PlatformScope, async_add_entities: AddConfigEntryEntitiesCallback
) -> None:
    """Add a sensor for each readable program once.

    Once per setup, before the sensors are added, the sensors of programs
    3 to 9 an earlier version created are removed
    (``remove_retired_programs``); a failure there never stops the sensors.
    """
    try:
        remove_retired_programs(scope)
    except Exception:  # a cleanup never stops the sensors
        _LOGGER.debug("Schedule sensors of programs 3 to 9 not removed", exc_info=True)
    track_aircon_entities(scope, async_add_entities, _programs)
