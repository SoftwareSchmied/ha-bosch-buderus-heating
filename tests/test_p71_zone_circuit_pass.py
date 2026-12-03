"""P71 F0 (#150): the circuit of a zone, worked out once per update pass.

Every entity of a zone asks for the zone's heating circuit several times per
pass; since P71 the answer is kept for the rest of that pass only. These
tests compare the new code with the previous search (copied here verbatim as
the reference) on a real Home Assistant setup: the state and every attribute
of every entity after each step must be the same. Synthetic plants only (the
ConnectKey zone fixture next to the K40 capture, once with a second heat
source); nothing here confirms behaviour on a real installation.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Iterator
from contextlib import ExitStack, contextmanager
from dataclasses import replace
from typing import Any

import pytest
from homeassistant.core import HomeAssistant

from custom_components.bosch_buderus_heating import (
    circuit_control_writes,
    zone_climate,
)
from custom_components.bosch_buderus_heating.coordinator import (
    BoschBuderusDataUpdateCoordinator,
)
from custom_components.bosch_buderus_heating.heating_climate import valid_resource
from custom_components.bosch_buderus_heating.observations import pair_for_path
from custom_components.bosch_buderus_heating.pointt import Gateway
from custom_components.bosch_buderus_heating.pointt.parsers import parse_resource
from custom_components.bosch_buderus_heating.update_gate import PassMemo
from custom_components.bosch_buderus_heating.zone_climate import (
    _CIRCUIT_MODE,
    _CIRCUIT_VALUE,
    _ZONE_ID,
    assigned_circuit,
    zone_number,
)
from tests.helpers.managed_runtime import wait_for_sources
from tests.helpers.rrc_cloud import (
    Clock,
    RrcCloud,
    cloud_patches,
    load_tree,
    with_containers,
)
from tests.test_local_selection import local
from tests.test_x40_golden import GATEWAY_ID, local_readings, managed_entry, source_of

FROZEN = "2026-12-03 10:00:00+00:00"
ZONES = tuple(f"/zones/zone{n}" for n in (1, 2, 4, 5, 6, 7, 8, 10))


def reference_circuit(
    coordinator: BoschBuderusDataUpdateCoordinator, root: str
) -> str | None:
    """The search before P71, verbatim: every call reads every path again."""
    number = zone_number(root)
    data = coordinator.data or {}
    circuits = {
        match.group(1) for path in data if (match := _CIRCUIT_MODE.fullmatch(path))
    }
    named: set[str | None] = set()
    for path in data:
        match = _ZONE_ID.fullmatch(path)
        if match is None:
            continue
        zone = valid_resource(coordinator, path)
        if (
            zone is None
            or isinstance(zone.value, bool)
            or not isinstance(zone.value, int | float)
            or zone.value != number
        ):
            continue
        assigned = valid_resource(coordinator, f"{match.group(1)}/assignedHC")
        value = (
            _CIRCUIT_VALUE.fullmatch(assigned.value.strip())
            if assigned is not None and isinstance(assigned.value, str)
            else None
        )
        named.add(f"/heatingCircuits/hc{value.group(1)}" if value else None)
    if named:
        circuit = next(iter(named)) if len(named) == 1 else None
        return circuit if circuit in circuits else None
    return next(iter(circuits)) if len(circuits) == 1 else None


def _resource(path: str, value: Any, kind: str = "stringValue", **extra: Any) -> Any:
    return parse_resource({"id": path, "type": kind, "value": value, **extra})


def _tree(hybrid: bool) -> dict[str, Any]:
    tree = {
        **load_tree("captures/k40-cloud-2026-11-05.json"),
        **load_tree("connectkey/zone-climate.json"),
        **load_tree("connectkey/zone-controls.json"),
    }
    if hybrid:
        # A second heat source (a boiler next to the heat pump), like #150.
        for resource in (
            _resource("/system/type", "eHybrid"),
            _resource("/heatSources/hs1/type", "Heatpump"),
            _resource("/heatSources/hs2/type", "GasBoiler"),
            _resource(
                "/heatSources/hs2/actualModulation", 40, "floatValue", unitOfMeasure="%"
            ),
            _resource("/heatSources/hs2/numberOfStarts", 812, "floatValue"),
        ):
            tree[resource.path] = resource
        # Listed by the heat sources, so that the discovery reaches it.
        tree.pop("/heatSources", None)
    return with_containers(tree)


def dump(hass: HomeAssistant) -> dict[str, Any]:
    """The state and every attribute of every entity, comparable as JSON."""
    return {
        state.entity_id: [
            state.state,
            json.loads(
                json.dumps(dict(state.attributes), default=repr, sort_keys=True)
            ),
        ]
        for state in sorted(hass.states.async_all(), key=lambda item: item.entity_id)
    }


# ------------------------------------------------------------------ steps


def _set(coordinator: Any, changes: dict[str, Any]) -> None:
    """A cloud cycle with these readings changed (None: the path is gone)."""
    data = dict(coordinator.data)
    for path, change in changes.items():
        if change is None:
            data.pop(path, None)
        elif callable(change):
            data[path] = change(data[path])
        else:
            snapshot = data[path]
            data[path] = replace(
                snapshot, resource=replace(snapshot.resource, value=change)
            )
    coordinator.async_set_updated_data(data)


def _unavailable(snapshot: Any) -> Any:
    return replace(snapshot, available=False)


def _devices(coordinator: Any, leaf: str) -> list[str]:
    return sorted(
        path
        for path in coordinator.data
        if path.startswith("/devices/") and path.endswith(f"/{leaf}")
    )


def _local_pass(coordinator: Any, runtime: Any, step: int) -> None:
    """A changed paired local reading: a narrowed pass of local readings."""
    data = coordinator.data or {}
    paired = sorted(
        o.request.path
        for o in runtime.observations
        if pair_for_path(o.request.path) is not None
        and o.request.path in data
        and data[o.request.path].resource.metadata.unit == "C"
        and not data[o.request.path].resource.metadata.writable
    )
    assert paired, "no paired temperature reading"
    path = paired[step % len(paired)]
    runtime.observations = [
        local(path, 20.0 + step * 0.1, monotonic=1000.0 + step)
        if o.request.path == path
        else o
        for o in runtime.observations
    ]
    coordinator._local_updated()


def _scenario(coordinator: Any, runtime: Any) -> Iterator[str]:
    """Every step a test compares; yields a name after each."""
    original = dict(coordinator.data)
    step = iter(range(10_000))

    def local_passes(count: int = 3) -> None:
        for _ in range(count):
            _local_pass(coordinator, runtime, next(step))

    yield "start"
    # The local readings arrive one by one, each a pass of its own.
    everything = list(runtime.observations)
    runtime.observations = []
    coordinator._local_updated()
    for observation in everything:
        runtime.observations = [*runtime.observations, observation]
        coordinator._local_updated()
    yield "local readings one by one"
    coordinator.async_update_listeners()
    yield "full pass"
    local_passes()
    yield "narrowed passes"
    assigned = _devices(coordinator, "assignedHC")
    zone_ids = _devices(coordinator, "zoneId")
    # The assignment changes between two passes, then narrowed passes follow.
    _set(coordinator, {assigned[0]: "hc2"})  # the devices of a zone disagree
    yield "one device of a zone to another circuit"
    local_passes()
    yield "narrowed passes after the change"
    _set(coordinator, dict.fromkeys(assigned[:2], "2"))
    yield "the whole zone to circuit 2 (number form)"
    local_passes()
    yield "narrowed passes on circuit 2"
    _set(coordinator, {zone_ids[2]: 10})
    yield "a device moves to another zone"
    _set(coordinator, {assigned[3]: None})
    yield "a circuit reading is gone"
    _set(coordinator, {zone_ids[4]: None})
    yield "a zone reading is gone"
    _set(coordinator, {assigned[5]: _unavailable, zone_ids[6]: _unavailable})
    yield "device readings not available"
    _set(coordinator, {zone_ids[7]: 1.0, zone_ids[8]: True})
    yield "zone numbers as float and as bool"
    _set(coordinator, {assigned[9]: " HC1 ", assigned[10]: "hc", assigned[11]: ""})
    yield "circuit readings unreadable"
    local_passes()
    yield "narrowed passes on the changed plant"
    _set(coordinator, dict.fromkeys(zone_ids, None))
    yield "no zone named by a device: two circuits"
    _set(coordinator, {"/heatingCircuits/hc2/operationMode": None})
    yield "no zone named by a device: a single circuit"
    local_passes()
    yield "narrowed passes with a single circuit"
    coordinator.async_set_updated_data(original)
    yield "the original readings again"
    local_passes()
    yield "narrowed passes at the end"


@contextmanager
def _plant(hass: HomeAssistant, hybrid: bool) -> Iterator[tuple[Any, Any, Any]]:
    cloud = RrcCloud(dict(_tree(hybrid)), forbidden=set(), missing_as_500=False)
    gateway = Gateway(GATEWAY_ID, device_type="k40")
    entry = managed_entry(hass, gateway)
    with ExitStack() as stack:
        stack.enter_context(cloud_patches(cloud, Clock(), gateway))
        stack.enter_context(local_readings())
        yield entry, cloud, stack


async def _run(
    hass: HomeAssistant,
    freezer: Any,
    hybrid: bool,
    circuit: Callable[[Any, str], str | None] | None,
) -> list[tuple[str, dict[str, Any]]]:
    """The dumps of every step; ``circuit`` replaces the zone's circuit."""
    freezer.move_to(FROZEN)
    found: list[tuple[str, dict[str, Any]]] = []
    with ExitStack() as patches, _plant(hass, hybrid) as (entry, _, _):
        if circuit is not None:
            for module in (zone_climate, circuit_control_writes):
                patch_ = patches.enter_context(pytest.MonkeyPatch.context())
                patch_.setattr(module, "assigned_circuit", circuit)
        assert await hass.config_entries.async_setup(entry.entry_id)
        await wait_for_sources(hass, entry, 1)
        await hass.async_block_till_done()
        coordinator = source_of(entry)
        assert ("/heatSources/hs2/type" in coordinator.data) is hybrid
        immediate(coordinator)
        runtime = coordinator.local_selection._runtime
        for name in _scenario(coordinator, runtime):
            await hass.async_block_till_done()
            found.append((name, dump(hass)))
        assert await hass.config_entries.async_remove(entry.entry_id)
        await hass.async_block_till_done()
    return found


def immediate(coordinator: Any) -> None:
    """Every pass of local readings at once (P71 F1 paces them otherwise)."""
    pacer = getattr(coordinator, "_local_passes", None)
    if pacer is not None:
        pacer.spacing = 0.0


def _differences(
    expected: list[tuple[str, dict[str, Any]]], actual: list[tuple[str, dict[str, Any]]]
) -> list[str]:
    assert [name for name, _ in expected] == [name for name, _ in actual]
    found = []
    for (name, before), (_, after) in zip(expected, actual, strict=True):
        for entity_id in sorted(before.keys() | after.keys()):
            if before.get(entity_id) != after.get(entity_id):
                expected_, actual_ = before.get(entity_id), after.get(entity_id)
                found.append(f"{name}: {entity_id}: {expected_} != {actual_}")
    return found


@pytest.mark.usefixtures("enable_custom_integrations")
@pytest.mark.parametrize("hybrid", [False, True], ids=["zones", "zones_hs1_hs2"])
async def test_every_state_and_attribute_is_the_one_of_the_previous_search(
    hass: HomeAssistant, freezer: Any, hybrid: bool
) -> None:
    reference = await _run(hass, freezer, hybrid, reference_circuit)
    new = await _run(hass, freezer, hybrid, None)
    assert not _differences(reference, new)
    # The steps really change what the zones show.
    shown = [
        {
            entity_id: item
            for entity_id, item in dump_.items()
            if entity_id.startswith("climate.")
        }
        for _, dump_ in new
    ]
    assert len({json.dumps(item, sort_keys=True) for item in shown}) >= 5
    circuits = {
        attributes.get("heating_circuit")
        for item in shown
        for _, attributes in item.values()
    }
    assert {"hc1", "hc2", None} <= circuits


@pytest.mark.usefixtures("enable_custom_integrations")
async def test_a_pass_searches_each_zone_once(
    hass: HomeAssistant, freezer: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Before P71 every zone entity searched on every question (~345 times per
    pass on a plant with ten zones); now once per zone and pass."""
    searches: list[str] = []
    find = zone_climate._find_circuit

    def counted(coordinator: Any, root: str) -> str | None:
        searches.append(root)
        return find(coordinator, root)

    monkeypatch.setattr(zone_climate, "_find_circuit", counted)
    freezer.move_to(FROZEN)
    with _plant(hass, False) as (entry, _, _):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await wait_for_sources(hass, entry, 1)
        await hass.async_block_till_done()
        coordinator = source_of(entry)
        immediate(coordinator)
        # The first pass also sets the baseline of the local readings.
        coordinator.async_update_listeners()
        for _ in range(3):
            searches.clear()
            coordinator.async_update_listeners()
            assert searches
            assert len(searches) == len(set(searches)) <= len(ZONES)
        assert await hass.config_entries.async_remove(entry.entry_id)
        await hass.async_block_till_done()


# ------------------------------------------------------------ unit cases


@pytest.fixture(name="zones")
def zone_coordinator(hass: HomeAssistant) -> BoschBuderusDataUpdateCoordinator:
    from tests.test_zone_climate import RESOURCES, zone_plant

    coordinator, _ = zone_plant.__wrapped__(hass)
    assert set(RESOURCES) <= set(coordinator.data)
    return coordinator


def _all(coordinator: Any, find: Callable[[Any, str], str | None]) -> dict[str, Any]:
    return {root: find(coordinator, root) for root in ZONES}


def test_outside_a_pass_every_call_searches_again(zones: Any) -> None:
    before = _all(zones, assigned_circuit)
    assert before == _all(zones, reference_circuit)
    snapshot = zones.data["/devices/device1/assignedHC"]
    zones.data["/devices/device1/assignedHC"] = replace(
        snapshot, resource=replace(snapshot.resource, value="hc2")
    )
    after = _all(zones, assigned_circuit)
    assert after == _all(zones, reference_circuit)
    assert after != before


def test_within_a_pass_the_answer_stays_and_the_next_pass_asks_again(
    zones: Any,
) -> None:
    zones.pass_memo = PassMemo(zones.data)
    first = _all(zones, assigned_circuit)
    assert first == _all(zones, reference_circuit)
    # A new pass (new snapshots) with another assignment: answered anew.
    data = dict(zones.data)
    snapshot = data["/devices/device1/assignedHC"]
    data["/devices/device1/assignedHC"] = replace(
        snapshot, resource=replace(snapshot.resource, value="hc2")
    )
    zones.data = data
    zones.pass_memo = PassMemo(zones.data)
    second = _all(zones, assigned_circuit)
    assert second == _all(zones, reference_circuit)
    assert second != first
    zones.pass_memo = None


def test_the_decision_from_the_stored_inventory_keeps_its_own_answer(
    zones: Any,
) -> None:
    """Within a pass, a zone climate is built (its circuit asked with the
    current readings) and then decided from the stored inventory: that
    question reads the stored readings and must not get the first answer."""
    stored = {
        path: zones.data[path].resource
        for path in zones.data
        if path.startswith("/devices/")
    }
    for path in _devices(zones, "zoneId"):
        zones.data[path] = _unavailable(zones.data[path])
    zones._stored_resources = stored
    zones.pass_memo = PassMemo(zones.data)
    current = _all(zones, assigned_circuit)
    assert current == _all(zones, reference_circuit)
    with zones.stored_as_fresh():
        assert zones.assuming_stored
        decided = _all(zones, assigned_circuit)
        assert decided == _all(zones, reference_circuit)
    assert decided != current
    assert not zones.assuming_stored
    assert _all(zones, assigned_circuit) == current
    zones.pass_memo = None
