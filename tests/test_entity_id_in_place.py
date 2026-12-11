"""HA27-4: an entity keeps working when its entity ID changes in place.

Up to Home Assistant 2027.10 a new entity ID, set in the entity registry,
removes the entity of a custom integration and adds it again
(``async_will_remove_from_hass`` and ``async_added_to_hass`` run again). From
2027.11 Home Assistant changes the entity ID in place for every integration:
neither method runs again, the entity keeps everything it set up when it was
added, and only the state moves to the new entity ID. Since Home Assistant
2026.11 an integration can choose this already (``async_entity_id_changed``);
these tests make Home Assistant choose it for every entity class of this
integration, as 2027.11 will.

Each plant of the golden master (``tests/test_x40_golden.py``) runs its
procedure; between the setup and the cycle every enabled entity of the plant
gets a new entity ID (``<old>_moved``). The cycle must reach every entity
under its new entity ID: states and state writes per entity are the ones of
the golden master, the old entity IDs have no state, nothing is logged as an
error and the entry unloads.

Home Assistant before 2026.11 has no change in place (always removes and adds
the entity again); the tests are skipped there. From 2027.11 the change in
place is the only way and nothing needs to be chosen.
"""

from __future__ import annotations

import json
import logging
from contextlib import ExitStack
from typing import Any
from unittest.mock import patch

import pytest
from homeassistant.const import MAJOR_VERSION, MINOR_VERSION
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity as entity_module
from homeassistant.helpers import entity_registry as er

from custom_components.bosch_buderus_heating.const import DOMAIN
from tests.test_x40_golden import PLANTS, RUNNERS, Writes, _path, differences

SUFFIX = "_moved"
IN_PLACE = hasattr(entity_module.Entity, "async_entity_id_changed")
# Up to 2027.10: Home Assistant asks this for each entity class.
CHOICE = getattr(entity_module, "_entity_class_requires_readd", None)
# From 2027.11 the change in place is the only way: nothing to choose.
ONLY_IN_PLACE = (MAJOR_VERSION, MINOR_VERSION) >= (2027, 11)

pytestmark = pytest.mark.skipif(
    not IN_PLACE,
    reason="Home Assistant before 2026.11 always removes and adds the entity again",
)


def test_the_change_in_place_can_still_be_chosen() -> None:
    """T2: without the private hook the test below would not choose the
    change in place: Home Assistant would remove and add every entity again
    and the test would pass without checking anything of HA27-4. A Home
    Assistant that renames the hook before 2027.11 fails here; adapt the test
    to its new name."""
    assert CHOICE is not None or ONLY_IN_PLACE, (
        "Home Assistant no longer offers _entity_class_requires_readd before"
        " 2027.11: the change in place is not chosen"
    )


class MovingWrites(Writes):
    """The state writes of the golden master; right before the cycle every
    enabled entity of this integration gets a new entity ID in place."""

    def __init__(self, hass: HomeAssistant) -> None:
        super().__init__()
        self.hass = hass
        self.moved: dict[str, str] = {}

    def phase(self, name: str | None) -> None:
        if name == "cycle":
            self.current = None  # the move itself is not a write of a phase
            self._move()
        super().phase(name)

    def _move(self) -> None:
        registry = er.async_get(self.hass)
        entries = [
            item
            for item in registry.entities.values()
            if item.platform == DOMAIN and not item.disabled
        ]
        assert entries, "the plant has no enabled entity"
        for item in entries:
            new = f"{item.entity_id}{SUFFIX}"
            had_state = self.hass.states.get(item.entity_id) is not None
            registry.async_update_entity(item.entity_id, new_entity_id=new)
            # Changed in place, nothing waits: the state moved at once.
            assert self.hass.states.get(item.entity_id) is None, item.entity_id
            assert (self.hass.states.get(new) is not None) is had_state, new
            self.moved[new] = item.entity_id
            for counter in self.phases.values():
                if item.entity_id in counter:
                    counter[new] = counter.pop(item.entity_id)


def _as_before(actual: dict[str, Any], moved: dict[str, str]) -> dict[str, Any]:
    """The snapshot with the entity IDs from before the move."""
    for row in actual["entities"]:
        if row["entity_id"] in moved:
            row["entity_id"] = moved[row["entity_id"]]
    return actual


@pytest.mark.parametrize("name", sorted(PLANTS))
@pytest.mark.usefixtures("enable_custom_integrations")
async def test_every_entity_keeps_working_after_its_entity_id_changed_in_place(
    hass: HomeAssistant, freezer: Any, caplog: pytest.LogCaptureFixture, name: str
) -> None:
    from tests.test_x40_golden import FROZEN

    freezer.move_to(FROZEN)
    if CHOICE is None and not ONLY_IN_PLACE:
        pytest.fail("the change in place cannot be chosen (see the test above)")
    plant = PLANTS[name]
    writes = MovingWrites(hass)
    with ExitStack() as stack:
        if CHOICE is not None:
            in_place = stack.enter_context(
                patch.object(
                    entity_module, "_entity_class_requires_readd", return_value=False
                )
            )
            stack.enter_context(
                patch.object(
                    entity_module.Entity,
                    "_async_readd_on_entity_id_change",
                    side_effect=AssertionError("removed and added again"),
                )
            )
        stack.enter_context(writes.counting())
        actual = await RUNNERS[plant.kind](hass, plant, writes)
    assert writes.moved
    if CHOICE is not None:
        # Each entity was changed in place (Home Assistant asked for its class).
        assert in_place.call_count >= len(writes.moved)
    errors = [
        record.getMessage()
        for record in caplog.records
        if record.levelno >= logging.ERROR
    ]
    assert not errors, f"{name}:\n" + "\n".join(errors)
    for old in writes.moved.values():
        assert hass.states.get(old) is None, old
    expected = json.loads(_path(name).read_text(encoding="utf-8"))
    found = differences(name, expected, _as_before(actual, writes.moved))
    assert not found, f"{name}:\n" + "\n".join(found)
