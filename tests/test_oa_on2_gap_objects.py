"""OA-ON-2-S28 (ON-2-T5, MOD-04 deep[4]): the entities of a reading only the
local access has (0f no. 26: shown under the cloud's entity, a paired gap
value such as the target temperature of a second circuit) keep an object
after the local access goes and the entry is reloaded or Home Assistant
starts anew in A or O. Without a source they are unavailable (plan 3.16)
as long as E16 does not remove them; a registered entity without any
object (a restored placeholder) is neither.

ON-2-T6 (RV-ON-2 round 6): OA-ON-2-S34 the way back (P10 with the local
access back: live, then after a reload or new start), OA-ON-2-S35 to -S37
the bounds of T5: a configured local access (also while it fails) leaves a
gap value its source, a value the cloud offers is no stand-in, and only the
app hands the row of a gap value to the local binding (O records as before).

Everything runs against the simulator of the mode harness.
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from custom_components.bosch_buderus_heating.connection_inventory import (
    ConnectionInventory,
    RetainedEntity,
)
from custom_components.bosch_buderus_heating.const import DOMAIN
from custom_components.bosch_buderus_heating.local_gap_fill import lost_gap_source
from tests.ha_test_helpers import MockConfigEntry
from tests.helpers.mode_harness import _placeholders, _stood_in, mode_harness
from tests.models.ha_chaos import ChaosHarness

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


# The way back: the start mode and the half of P10 (remove_local, add_local).
BACK: dict[str, tuple[str, str]] = {
    "AL-A-AL-restart": ("AL", "restart"),
    "AL-A-AL-reload": ("AL", "reload"),
    "OL-O-OL-restart": ("OL", "restart"),
    "OL-O-OL-reload": ("OL", "reload"),
}


def _live(register: Any, entity_ids: list[str]) -> list[str]:
    """The entities of ``entity_ids`` that are no real object with a value
    from the local access in ``register`` (none: all of them are)."""
    shown = set(_gap_entities(register))
    return sorted(
        entity_id
        for entity_id in entity_ids
        if entity_id not in shown
        or register.states[entity_id].get("sourceless")
        or register.states[entity_id]["state"] in ("unavailable", "unknown")
    )


@pytest.mark.parametrize("way", sorted(BACK))
async def test_oa_on_2_s34_a_gap_value_is_live_again_with_the_local_access_back(
    hass, enable_custom_integrations, hass_storage, tmp_path, way
) -> None:
    """OA-ON-2-S34 (P10, the local access back): the gap values of S28 lose
    their source with the local access; once it is added again each is a
    real object with its value from the local access live, and after a
    reload or new start as well (no placeholder, no stand-in of a real
    object)."""
    start, half = BACK[way]
    harness = mode_harness(
        hass, start, hass_storage=hass_storage, tmp_path=tmp_path, source_on=True
    )
    async with harness:
        await harness.advance(300, step=60)
        await harness.complete_local_scan()
        gap = _gap_entities(harness.register())
        assert gap, "no gap value shown from the local access"
        await harness.run_step("remove_local")
        await harness.advance(300, step=60)
        assert harness.current_mode() == start.replace("L", "")
        await harness.run_step("add_local")
        await harness.advance(300, step=60)
        await harness.complete_local_scan()
        assert harness.current_mode() == start
        live = harness.register()
        assert not _live(live, gap), (gap, _live(live, gap))
        reloaded, restarted = await harness.reload_and_restart((half,))
        register = reloaded if half == "reload" else restarted
        assert register is not None
        missing = sorted(
            set(_placeholders(register) + _stood_in(register, live)) & set(gap)
        )
        assert not missing, (gap, missing)
        await harness.complete_local_scan()
        again = harness.register()
        assert not _live(again, gap), (gap, _live(again, gap))


PATH = "/heatingCircuits/hc2/currentRoomSetpoint"


def _view(**changes: Any) -> SimpleNamespace:
    view = SimpleNamespace(
        local_selection=SimpleNamespace(has_configured_local_access=False),
        showed_local_gap=lambda path: path == PATH,
        resources={},
        data={},
    )
    for key, value in changes.items():
        setattr(view, key, value)
    return view


def test_oa_on_2_s35_only_a_gap_value_no_source_delivers_has_none() -> None:
    """OA-ON-2-S35 (lost_gap_source): without a source only a gap value the
    view showed from the local access, while no local access of the plant is
    configured (an outage keeps it) and the cloud neither offers nor
    delivers its path."""
    assert lost_gap_source(_view(), PATH)
    assert not lost_gap_source(_view(), "/heatingCircuits/hc3/currentRoomSetpoint")
    assert not lost_gap_source(_view(), None)
    configured = SimpleNamespace(has_configured_local_access=True)
    assert not lost_gap_source(_view(local_selection=configured), PATH)
    assert not lost_gap_source(_view(local_selection=None), PATH)
    assert not lost_gap_source(_view(showed_local_gap=None), PATH)
    assert not lost_gap_source(_view(resources={PATH: object()}), PATH)
    assert not lost_gap_source(_view(data={PATH: 20.5}), PATH)
    assert lost_gap_source(_view(data=None), PATH)


async def test_oa_on_2_s36_a_local_outage_leaves_a_gap_value_its_source(
    hass, enable_custom_integrations, hass_storage, tmp_path
) -> None:
    """OA-ON-2-S36: while the configured local access of AL fails and its
    readings expire, the gap values stay entities with a source (unavailable
    for the outage, no stand-in); back, they show their values again."""
    harness = ChaosHarness(
        hass, "AL", hass_storage=hass_storage, tmp_path=tmp_path, source_on=True
    )
    async with harness:
        await harness.advance(300, step=60)
        await harness.complete_local_scan()
        gap = _gap_entities(harness.register())
        assert gap, "no gap value shown from the local access"
        harness.outage("local", True)
        await harness.advance(900, step=60)
        down = harness.register()
        assert harness.current_mode() == "AL"
        assert not set(_placeholders(down)) & set(gap), _placeholders(down)
        sourceless = sorted(e for e in gap if down.states[e].get("sourceless"))
        assert not sourceless, sourceless
        harness.outage("local", False)
        await harness.advance(300, step=60)
        await harness.complete_local_scan()
        back = harness.register()
        assert not _live(back, gap), (gap, _live(back, gap))


@pytest.mark.parametrize("start", ["AL", "OL"])
async def test_oa_on_2_s37_only_the_app_hands_the_row_of_a_gap_value_on(
    hass, enable_custom_integrations, hass_storage, tmp_path, start
) -> None:
    """OA-ON-2-S37 (plan 3.14): under the app the plant's local binding
    records the gap values it delivers (T5); under the Open Web API (O: its
    way moves no entry, nothing is carried) the cloud binding records
    them as before."""
    harness = mode_harness(
        hass, start, hass_storage=hass_storage, tmp_path=tmp_path, source_on=True
    )
    async with harness:
        await harness.advance(300, step=60)
        await harness.complete_local_scan()
        assert harness.entry is not None
        managed = harness.entry.runtime_data
        runtime = managed.connections
        gaps: set[str] = set()
        for key in runtime.snapshot.bindings:
            view = runtime.display_data(key)
            if callable(local_gaps := getattr(view, "local_gaps", None)):
                gaps |= set(local_gaps())
        rows = [
            item for item in managed.inventory.entities if item.resource_path in gaps
        ]
        assert rows, ("no row of a gap value", sorted(gaps))
        for item in rows:
            access = runtime.plant_access(item.target_id)
            assert access.local is not None and access.active_cloud is not None
            expected = access.local if start == "AL" else access.active_cloud
            assert item.binding_id == expected, (start, item.resource_path)
