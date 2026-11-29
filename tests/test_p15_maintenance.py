"""P15: maintenance and performance measures of 0.9.3-beta.8 (X105, X106, X51).

Pure rearrangements: each measure keeps the answers of the code it replaced.
"""

from __future__ import annotations

import re
from types import SimpleNamespace

import pytest

from custom_components.bosch_buderus_heating import (
    derived_inputs,
    energy_contracts,
    local_state,
)
from custom_components.bosch_buderus_heating.local_state import (
    LocalCondition,
    LocalSourceState,
)
from custom_components.bosch_buderus_heating.pointt import Resource, ResourceMetadata
from custom_components.bosch_buderus_heating.update_gate import PassMemo, per_pass
from tests.test_local_probe import CONTEXT
from tests.test_managed_local import prepared as prepared
from tests.test_managed_local import ready


# ------------------------------------------------------------------ X105
class _Coordinator:
    """A coordinator with weak references, as the real one."""

    def __init__(self, data, local=()):
        self.data = data
        self.local_selection = SimpleNamespace(
            local_only_observations=lambda: dict.fromkeys(local)
        )


_PATTERN = re.compile(r"/heatSources/hs1/.*")


def test_known_paths_are_kept_per_coordinator_and_follow_new_snapshots():
    derived_inputs._KNOWN.clear()
    first = _Coordinator(dict.fromkeys(["/heatSources/hs1/a", "/dhwCircuits/x"]))
    second = _Coordinator(dict.fromkeys(["/heatSources/hs1/b"]), ["/heatSources/hs1/c"])
    for _ in range(3):
        assert derived_inputs.known_paths(first, _PATTERN) == ("/heatSources/hs1/a",)
        assert derived_inputs.known_paths(second, _PATTERN) == (
            "/heatSources/hs1/b",
            "/heatSources/hs1/c",
        )
    # Each coordinator keeps its own answer: the other one never replaces it.
    assert derived_inputs._KNOWN[first].found[_PATTERN] == ("/heatSources/hs1/a",)
    assert len(derived_inputs._KNOWN) == 2
    # New snapshots (a new mapping) and new local paths are asked again.
    first.data = dict.fromkeys(["/heatSources/hs1/a", "/heatSources/hs1/z"])
    assert derived_inputs.known_paths(first, _PATTERN) == (
        "/heatSources/hs1/a",
        "/heatSources/hs1/z",
    )
    second.local_selection = SimpleNamespace(local_only_observations=dict)
    assert derived_inputs.known_paths(second, _PATTERN) == ("/heatSources/hs1/b",)
    # Gone with its coordinator.
    del first
    assert len(derived_inputs._KNOWN) == 1


def _energy(path, value):
    return Resource(
        path,
        values=({"compressor": value},),
        metadata=ResourceMetadata(resource_type="emonValue", unit="kWh"),
    )


def test_the_same_energy_path_of_two_gateways_keeps_both_assessments():
    energy_contracts._ASSESSED.clear()
    one = _energy("/heatSources/emon/total", 1.0)
    two = _energy("/heatSources/emon/total", 2.0)
    first = energy_contracts.assess_energy(one)
    second = energy_contracts.assess_energy(two)
    assert energy_contracts.assess_energy(one) is first
    assert energy_contracts.assess_energy(two) is second
    assert first != second


def test_the_oldest_energy_assessment_makes_room():
    energy_contracts._ASSESSED.clear()
    kept = [
        _energy(f"/heatSources/emon/p{n}", float(n))
        for n in range(energy_contracts._MAX_ASSESSED + 1)
    ]
    answers = [energy_contracts.assess_energy(resource) for resource in kept]
    assert len(energy_contracts._ASSESSED) == energy_contracts._MAX_ASSESSED
    assert id(kept[0]) not in energy_contracts._ASSESSED
    assert energy_contracts.assess_energy(kept[-1]) is answers[-1]


def _state(context):
    return LocalSourceState(context, LocalCondition.INITIALIZING)


def test_a_published_state_check_keeps_the_contexts_used_last():
    local_state._VALIDATED.clear()
    contexts = [
        CONTEXT.identity.__class__(
            CONTEXT.identity.namespace,
            CONTEXT.identity.owner_id,
            CONTEXT.identity.connection_id,
            generation,
        )
        for generation in range(local_state._MAX_VALIDATED + 1)
    ]
    for context in contexts[:3]:
        _state(context)
    _state(contexts[0])  # used again: the second one is now the oldest
    _state(contexts[3])
    _state(contexts[4])
    assert set(local_state._VALIDATED) == {contexts[0], *contexts[2:]}
    # Every generation of the connection goes with it.
    local_state.forget_validated(CONTEXT.identity.connection_id)
    assert not local_state._VALIDATED
    local_state._VALIDATED.clear()


async def test_a_stopped_local_access_keeps_no_checked_views(hass, prepared):
    local_state._VALIDATED.clear()
    state = await ready(hass, prepared)
    connection = state.context.connection_id
    assert any(c.connection_id == connection for c in local_state._VALIDATED)
    await prepared.runtime.close()
    assert not any(c.connection_id == connection for c in local_state._VALIDATED)


def test_an_answer_is_shared_within_one_update_pass_only():
    calls = []
    coordinator = SimpleNamespace(data={}, pass_memo=None)

    def compute():
        calls.append(1)
        return len(calls)

    # Outside a pass: worked out every time.
    assert per_pass(coordinator, "k", compute) == 1
    assert per_pass(coordinator, "k", compute) == 2
    coordinator.pass_memo = PassMemo(coordinator.data)
    assert per_pass(coordinator, "k", compute) == 3
    assert per_pass(coordinator, "k", compute) == 3
    assert per_pass(coordinator, "other", compute) == 4
    # New snapshots within the pass: asked again.
    coordinator.data = {}
    assert per_pass(coordinator, "k", compute) == 5


async def test_the_holiday_readings_are_worked_out_once_per_update_pass(hass):
    from unittest.mock import patch

    from custom_components.bosch_buderus_heating import calendar
    from custom_components.bosch_buderus_heating.calendar import (
        BoschBuderusHolidayCalendar,
    )
    from custom_components.bosch_buderus_heating.holidays import HOLIDAY_LIST_PATH
    from tests.test_calendar import _coordinator as calendar_coordinator

    periods = Resource(
        path=HOLIDAY_LIST_PATH,
        value=[
            {
                "id": "one",
                "start": "2030-01-02T00:00:00Z",
                "end": "2030-01-05T00:00:00Z",
            }
        ],
        has_value=True,
    )
    coordinator = calendar_coordinator(hass, (periods,))
    entities = [BoschBuderusHolidayCalendar(coordinator) for _ in range(3)]
    parsed = []
    original = calendar.parse_holiday_state

    def counting(*args, **kwargs):
        parsed.append(1)
        return original(*args, **kwargs)

    seen = []

    def listener():
        assert coordinator.pass_memo is not None
        seen.extend(
            (entity.available, entity.event, entity._state) for entity in entities
        )

    coordinator.async_add_listener(listener)
    with patch.object(calendar, "parse_holiday_state", counting):
        coordinator.async_update_listeners()
        # One parse of the shown and one of the current readings for all.
        assert len(parsed) == 2
        assert len({id(state) for *_, state in seen}) == 1
        assert coordinator.pass_memo is None
        # Outside a pass every question is worked out again.
        assert entities[0]._state == entities[0]._state
        assert len(parsed) == 4


class _Lifecycle:
    def __init__(self):
        self.unloads = []

    def async_on_unload(self, callback):
        self.unloads.append(callback)


class _DiscoveryCoordinator:
    def __init__(self, data):
        self.data = data
        self.listeners = []
        self.stored = {}

    def async_add_listener(self, listener):
        self.listeners.append(listener)
        return lambda: None

    def stored_resources(self):
        return self.stored

    def pass_(self):
        for listener in self.listeners:
            listener()


def _fake_entity(shown, built):
    class Fake:
        def __init__(self, coordinator, root):
            self.root = root
            built.append(root)

        @property
        def available(self):
            return shown.get(self.root, False)

    return Fake


@pytest.mark.parametrize("platform", ["zone", "water_heater"])
def test_a_circuit_not_shown_yet_is_not_built_again_on_every_pass(
    monkeypatch, platform
):
    from custom_components.bosch_buderus_heating import (
        pointt_water_heater,
        zone_climate,
    )

    shown, built, added = {}, [], []
    if platform == "zone":
        root = "/zones/zone1"
        paths = [f"{root}/heating/operationMode", "/gateway/x"]
        monkeypatch.setattr(zone_climate, "ZoneClimate", _fake_entity(shown, built))
        monkeypatch.setattr(
            zone_climate, "context_of", lambda c: SimpleNamespace(rrc_plant=False)
        )
        track = zone_climate.track_zone_climates
    else:
        root = "/dhwCircuits/dhw1"
        paths = [f"{root}/operationMode", "/gateway/x"]
        monkeypatch.setattr(
            pointt_water_heater, "PointTWaterHeater", _fake_entity(shown, built)
        )
        track = pointt_water_heater.track_pointt_water_heaters
    coordinator = _DiscoveryCoordinator(dict.fromkeys(paths))
    track(_Lifecycle(), coordinator, added.extend)
    for _ in range(5):
        coordinator.pass_()
    # One probe for the circuit, never a new one while it stays unavailable.
    assert built == [root] and not added
    shown[root] = True
    coordinator.pass_()
    assert [entity.root for entity in added] == [root]
    count = len(built)
    coordinator.pass_()
    assert len(built) == count and len(added) == 1
