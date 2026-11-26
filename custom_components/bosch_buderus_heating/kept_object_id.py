"""Entity IDs that stay when the name of an entity changes."""

from __future__ import annotations

from homeassistant.helpers.entity import Entity


class KeptObjectId(Entity):
    """A renamed entity whose new entity gets the entity ID of its old name.

    Home Assistant makes the entity ID of a new entity from its name. When a
    name changes (P16e, 0.9.3-beta.7: "Heating circuit 1 \N{EN DASH} Boost"
    instead of "HC 1: Boost"), ``_kept_object_id`` holds the name before,
    so a new installation gets the same entity ID as before. An existing
    entity keeps its entity ID anyway, and a name set in Home Assistant
    stays; only the shown name of an entity without a name of its own
    changes.
    """

    _kept_object_id: str | None = None

    @property
    def suggested_object_id(self) -> str | None:
        if self._kept_object_id is not None:
            return self._kept_object_id
        return super().suggested_object_id
