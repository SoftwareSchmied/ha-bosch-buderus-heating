"""R-25: the solar commissioning of an air conditioner (read only).

The unit can be paired with a solar inverter in the app; the state of that
pairing decides whether solar operation is offered. Home Assistant shows
the state (``/pv/commissioning/state``) and, where the unit answers it, the
commissioning switch (``/pv/commissioning/enable``) as diagnostic sensors,
disabled by default, each only once the unit answered it. Both are read along
in the bulk request of each cycle (``aircon_policies.POLL_PATHS``) and shown
as reported. Nothing is written: the pairing, with the address and port of
the inverter (``params``, never read), is set up in the app.
"""

from __future__ import annotations

from collections.abc import Iterable
from functools import partial
from typing import Final

from homeassistant.components.sensor import SensorEntity
from homeassistant.const import EntityCategory
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .aircon import AirconCoordinator
from .aircon_entity import AirconEntity, track_aircon_entities
from .aircon_policies import (
    PV_COMMISSIONING_ENABLE,
    PV_COMMISSIONING_PATHS,
    PV_COMMISSIONING_STATE,
)
from .platform_scope import PlatformScope

# A reported state is a short word; anything longer is not shown.
MAX_STATE_LENGTH: Final = 32
_TRANSLATION_KEYS: Final = {
    PV_COMMISSIONING_STATE: "aircon_pv_commissioning_state",
    PV_COMMISSIONING_ENABLE: "aircon_pv_commissioning_enable",
}


def _key(path: str) -> str:
    return path.strip("/").replace("/", ":")


def commissioning_text(value: object) -> str | None:
    """The reported value as a short text; None for anything else."""
    if isinstance(value, bool):
        return "on" if value else "off"
    if (
        isinstance(value, str)
        and 0 < len(value.strip()) <= MAX_STATE_LENGTH
        and value.isprintable()
    ):
        return value.strip()
    return None


class AirconPvCommissioning(AirconEntity, SensorEntity):
    """The state or the switch of the solar commissioning, as reported."""

    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_entity_registry_enabled_default = False

    def __init__(self, coordinator: AirconCoordinator, path: str) -> None:
        super().__init__(coordinator, _key(path))
        self._path = path
        self._attr_translation_key = _TRANSLATION_KEYS[path]

    @property
    def available(self) -> bool:
        return super().available and self.coordinator.resource(self._path) is not None

    @property
    def native_value(self) -> str | None:
        return commissioning_text(self.coordinator.value(self._path))


def _sensors(
    coordinator: AirconCoordinator,
) -> Iterable[tuple[str, partial[AirconPvCommissioning]]]:
    for path in PV_COMMISSIONING_PATHS:
        resource = coordinator.resource(path)
        if resource is not None and resource.has_value:
            yield _key(path), partial(AirconPvCommissioning, coordinator, path)


def track_aircon_pv_commissioning_sensors(
    scope: PlatformScope, async_add_entities: AddConfigEntryEntitiesCallback
) -> None:
    """Add each reading once the unit answered it with a value."""
    track_aircon_entities(scope, async_add_entities, _sensors)
