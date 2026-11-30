"""K-E3: a reading next to a control of the same value says "(state)".

A control (a number, select, switch, time or text entity) and the sensor that
reads the same value of the same device had the same name since the controls
are named like every other entity of their group ("Heating circuit 1 -
Boost"). The reading gets "(state)" after its name ("(Status)" in German), in
the language of Home Assistant, like the "(local)" and "(cloud)" of the
per-source sensors.

The pair is found by the resource, never by the name: the control's unique ID
is the one of the reading with ``:control`` (both are made from the path, so
both belong to the same device). Some gateways report the state of a setting
under a path of their own (``_STATE_OF``), and some controls write a
value through another path (``_WRITTEN_BY``). Only the shown name changes: the
entity ID stays the one of the name without the addition, also for a new
installation, and a name set in Home Assistant stays. The registry keeps the
new name for an existing entry too, also for a disabled one.

The platforms of an entry are set up side by side, so a reading may be handed
to Home Assistant before its control; it is renamed when the control comes.
"""

from __future__ import annotations

from types import MappingProxyType
from typing import TYPE_CHECKING, Any, Final

from homeassistant.const import Platform
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.entity import Entity

from .const import DOMAIN
from .i18n import localize

if TYPE_CHECKING:
    # Home Assistant 2026.12 renames it (``Undefined``) and warns on the
    # import of the old name; the name is only needed for the type.
    from homeassistant.helpers.typing import UndefinedType

CONTROL_SUFFIX: Final = ":control"
READ_PLATFORMS: Final = frozenset({Platform.SENSOR, Platform.BINARY_SENSOR})
# A reading of the state of a setting under a path of its own (after the
# gateway ID of the unique ID) -> the setting the control writes.
_STATE_OF: Final = MappingProxyType(
    {
        # The silent mode of a K40 as its local access reports it.
        "local_only:system:powerConstraints:silentMode:status": (
            "system:silentMode:enabled"
        ),
        # P19-F1: the same reading from the cloud.
        "system:powerConstraints:silentMode:status": "system:silentMode:enabled",
    }
)


# A reading -> the unique ID (after the gateway ID) of a control that writes
# its value through another path: the boost of an RRC 2.0 room controller
# (CT200, TC100.2) is written through one structure, ``boostShortcut``.
_WRITTEN_BY: Final = MappingProxyType(
    {
        f"heatingCircuits:hc1:{reading}": f"heatingCircuits:hc1:boostShortcut:{role}"
        for reading, role in (
            ("boostMode", "switch"),
            ("boostTemperature", "temperature"),
            ("boostDuration", "duration"),
        )
    }
)
_OTHER_CONTROLS: Final = frozenset(_WRITTEN_BY.values())


def state_suffix(language: object) -> str:
    """The word in brackets after the name of a reading with a control."""
    return localize(language, "Status", "state")


def control_unique_id(unique_id: str) -> str:
    """The unique ID of the control of the value a reading shows."""
    gateway, _, rest = unique_id.partition(":")
    return f"{gateway}:{_STATE_OF.get(rest, rest)}{CONTROL_SUFFIX}"


def control_unique_ids(unique_id: str) -> tuple[str, ...]:
    """The unique IDs of every control that may write the value a reading
    shows (a gateway reports one of them)."""
    gateway, _, rest = unique_id.partition(":")
    other = _WRITTEN_BY.get(rest)
    usual = control_unique_id(unique_id)
    return (usual,) if other is None else (usual, f"{gateway}:{other}")


def is_control(unique_id: str) -> bool:
    """Whether a unique ID is the one of a control of a reading's value."""
    return unique_id.endswith(CONTROL_SUFFIX) or (
        unique_id.partition(":")[2] in _OTHER_CONTROLS
    )


class StateTwinName(Entity):
    """A reading whose name gets "(state)" once a control of its value is
    handed to Home Assistant on the same device."""

    _state_twin: bool = False

    def _twin_hass(self) -> HomeAssistant | None:
        hass = self.hass or getattr(getattr(self, "coordinator", None), "hass", None)
        return hass if isinstance(hass, HomeAssistant) else None

    def _name_internal(self, *args: Any, **kwargs: Any) -> str | UndefinedType | None:
        # A method of Home Assistant itself: everything it hands over is
        # passed on, so a later change of its arguments keeps the names.
        name = super()._name_internal(*args, **kwargs)
        if not self._state_twin or not isinstance(name, str) or not name:
            return name
        hass = self._twin_hass()
        language = hass.config.language if hass is not None else "en"
        return f"{name} ({state_suffix(language)})"

    @property
    def suggested_object_id(self) -> str | None:
        # The entity ID of a new entity comes from the name without "(state)"
        # (also where Home Assistant takes the cached name).
        twin, self._state_twin = self._state_twin, False
        self.__dict__.pop("name", None)
        try:
            return super().suggested_object_id
        finally:
            self._state_twin = twin
            self.__dict__.pop("name", None)

    @callback
    def mark_state_twin(self, domain: str) -> None:
        """A control of the same value exists: "(state)" from now on.

        Before Home Assistant registered the reading, its name already has
        it. A registered one (also a disabled one, which Home Assistant does
        not add) gets the new name in the registry; an added one shows it at
        once (the registry update writes its state).
        """
        if self._state_twin:
            return
        self._state_twin = True
        # Home Assistant caches the name.
        self.__dict__.pop("name", None)
        hass = self._twin_hass()
        if hass is None or self.unique_id is None:
            return
        registry = er.async_get(hass)
        entity_id = registry.async_get_entity_id(domain, DOMAIN, self.unique_id)
        entry = registry.async_get(entity_id) if entity_id is not None else None
        if entry is None or not entry.original_name:
            return
        suffix = f" ({state_suffix(hass.config.language)})"
        if not entry.original_name.endswith(suffix):
            registry.async_update_entity(
                entry.entity_id, original_name=entry.original_name + suffix
            )


class _Twins:
    """The controls and readings of one source handed to Home Assistant."""

    def __init__(self) -> None:
        self.controls: set[str] = set()
        # Control unique ID -> (platform, reading) of each reading of its value
        # (a setting may have two, such as the silent mode of a K40). Also a
        # disabled reading, which Home Assistant does not keep, is kept here.
        self.readings: dict[str, list[tuple[str, StateTwinName]]] = {}

    def note(self, domain: str, entity: Entity) -> None:
        unique_id = entity.unique_id
        if not unique_id:
            return
        if domain in READ_PLATFORMS:
            if not isinstance(entity, StateTwinName):
                return
            for control in control_unique_ids(unique_id):
                readings = self.readings.setdefault(control, [])
                # A new entity object of the same reading replaces the earlier
                # one.
                readings[:] = [
                    item for item in readings if item[1].unique_id != unique_id
                ]
                readings.append((domain, entity))
                if control in self.controls:
                    entity.mark_state_twin(domain)
        elif is_control(unique_id):
            self.controls.add(unique_id)
            for found_domain, reading in self.readings.get(unique_id, ()):
                reading.mark_state_twin(found_domain)


# The table of a coordinator (source) is an attribute of it: it goes with
# the coordinator. A table kept elsewhere would keep it alive through its
# readings, which refer to it.
_ATTRIBUTE: Final = "_state_twins"


@callback
def note_entity(domain: str, entity: Entity) -> None:
    """Note an entity handed to Home Assistant, enabled or not; a reading
    and the control of its value find each other in either order."""
    coordinator = getattr(entity, "coordinator", None)
    if coordinator is None:
        return
    twins = getattr(coordinator, _ATTRIBUTE, None)
    if not isinstance(twins, _Twins):
        twins = _Twins()
        try:
            setattr(coordinator, _ATTRIBUTE, twins)
        except AttributeError:  # pragma: no cover - a source without attributes
            return
    twins.note(str(domain), entity)
