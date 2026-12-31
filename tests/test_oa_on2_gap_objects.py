"""OA-ON-2-S28 (ON-2-T5, MOD-04 deep[4]): the entities of a reading only the
local access has (0f no. 26: shown under the cloud's entity, a paired gap
value such as the target temperature of a second circuit) keep an object
after the local access goes and the entry is reloaded or Home Assistant
starts anew in A or O. Without a source they are unavailable (plan 3.16)
as long as E16 does not remove them; a registered entity without any
object (a restored placeholder) is neither.

Everything runs against the simulator of the mode harness.
"""

from __future__ import annotations

from typing import Any

import pytest

from custom_components.bosch_buderus_heating.connection_inventory import (
    ConnectionInventory,
    RetainedEntity,
)
from custom_components.bosch_buderus_heating.const import DOMAIN
from tests.ha_test_helpers import MockConfigEntry
from tests.helpers.mode_harness import _placeholders, _stood_in, mode_harness

pytestmark = pytest.mark.usefixtures("socket_enabled")

# The way: the start mode, the step and the half of P10.
WAYS: dict[str, tuple[str, str, str]] = {
    "AL-A-restart": ("AL", "remove_local", "restart"),
    "AL-A-reload": ("AL", "remove_local", "reload"),
    "OL-O-restart": ("OL", "remove_local", "restart"),
    "OL-O-reload": ("OL", "remove_local", "reload"),
}


def _gap_entities(register: Any) -> list[str]:
    """The switched-on entities with a cloud ID shown from the local access
    (the attribute source "local": a paired gap value, or a reading the
    local access has first)."""
    return sorted(
        entity_id
        for entity_id, source in register.sources.items()
        if source == "local"
        and entity_id in register.states
        and not register.states[entity_id]["restored"]
    )


@pytest.mark.parametrize("way", sorted(WAYS))
async def test_oa_on_2_s28_a_gap_value_keeps_its_object_without_the_local_access(
    hass, enable_custom_integrations, hass_storage, tmp_path, way
) -> None:
    """OA-ON-2-S28: in AL and OL the target temperatures of the second and
    third circuit and the temperature of the second hot water circuit come
    from the local access only (gap values under the cloud's entity). After
    the local access is removed and the entry reloaded or Home Assistant
    started anew in A or O, each is still an object (unavailable without a
    source), no registered entity without one; and what it is right after
    the local access went (ON-2-T5: already without a source, as the
    stand-in a new start builds) it is after the reload or new start as
    well (P10: no stand-in of a real object)."""
    start, step, half = WAYS[way]
    harness = mode_harness(
        hass, start, hass_storage=hass_storage, tmp_path=tmp_path, source_on=True
    )
    async with harness:
        await harness.advance(300, step=60)
        await harness.complete_local_scan()
        gap = _gap_entities(harness.register())
        assert gap, "no gap value shown from the local access"
        await harness.run_step(step)
        await harness.advance(300, step=60)
        assert harness.current_mode() == start.replace("L", "")
        after = harness.register()
        assert not set(_placeholders(after)) & set(gap), _placeholders(after)
        reloaded, restarted = await harness.reload_and_restart((half,))
        register = reloaded if half == "reload" else restarted
        assert register is not None
        # P10: what was a real object before is one after it as well, no
        # placeholder and no stand-in without a source of a real object.
        missing = sorted(
            set(_placeholders(register) + _stood_in(register, after)) & set(gap)
        )
        assert not missing, (gap, missing)


def _row(binding_id: str, target_id: str = "plant") -> RetainedEntity:
    path = "/heatingCircuits/hc2/currentRoomSetpoint"
    unique_id = "000123:heatingCircuits:hc2:currentRoomSetpoint"
    return RetainedEntity(
        "sensor", unique_id, target_id, binding_id, "pointt", unique_id, path
    )


async def test_oa_on_2_s29_the_local_binding_takes_over_the_row_of_a_gap_value(
    hass,
) -> None:
    """OA-ON-2-S29 (plan 3.14): the row of a gap value the app's binding
    wrote is taken over by the plant's local binding that delivers it; a
    row of another binding or plant, or without a take-over, stays."""
    entry = MockConfigEntry(domain=DOMAIN, entry_id="s29")
    entry.add_to_hass(hass)
    inventory = ConnectionInventory(hass, entry)
    assert inventory.record_view(_row("app"))
    assert not inventory.record_view(_row("local"))
    assert not inventory.record_view(_row("local"), take_over="other")
    assert not inventory.record_view(_row("local", "elsewhere"), take_over="app")
    assert [item.binding_id for item in inventory.entities] == ["app"]
    assert inventory.record_view(_row("local"), take_over="app")
    assert [item.binding_id for item in inventory.entities] == ["local"]
