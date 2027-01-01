"""DEV-NAME (option 1b): an entity of the heat sources gets its name only
once the facts of the name are known.

Home Assistant takes the entity ID from the name it sees when it first
registers an entity. The group of a heat source reading is named "Heat
pump" or "Heat generator" after the heat sources and their types
(``device.grouped_entity_name``). Each access can learn these facts after
readings whose names they decide: the app's discovery asks the types one
level below the readings of the heat sources, a wave of the Open Web API
leaves them open, the local access asks the readings of the heat sources
before their types. In every order the names, and so the entity IDs, are
those of the order with the facts first: single heat pump, cascade, hybrid
and boiler. The same holds for the names the plant model's result decides
(the boiler's heat of a hybrid system, X112): the platforms wait until the
model has read its stored row; the local-only sensors wait for the facts
the Open Web API left open. Every value and ID is synthetic.
"""

from __future__ import annotations

import asyncio
import re
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest
from freezegun.api import FrozenDateTimeFactory
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util

from custom_components.bosch_buderus_heating import discovery_partial, local_gap_fill
from custom_components.bosch_buderus_heating.burner_share import hybrid_plant
from custom_components.bosch_buderus_heating.const import DOMAIN
from custom_components.bosch_buderus_heating.coordinator import (
    BoschBuderusDataUpdateCoordinator,
    ResourceSnapshot,
)
from custom_components.bosch_buderus_heating.derived_store import (
    DerivedStore,
    derived_store,
)
from custom_components.bosch_buderus_heating.device import grouped_entity_name
from custom_components.bosch_buderus_heating.dhw_charge import (
    DhwChargeEvent,
    charge_capable,
    track_dhw_charge_event,
)
from custom_components.bosch_buderus_heating.dhw_charge import (
    unique_id as dhw_charge_unique_id,
)
from custom_components.bosch_buderus_heating.discovery_partial import (
    HEAT_SOURCES,
    fact_paths,
    names_waiting,
    waits_for_names,
)
from custom_components.bosch_buderus_heating.entity_keys import semantic_key
from custom_components.bosch_buderus_heating.local_api.catalog import request_for_path
from custom_components.bosch_buderus_heating.local_only_sensor import (
    local_only_unique_id,
    track_local_only_sensors,
)
from custom_components.bosch_buderus_heating.local_polling._data import NAME_FACTS
from custom_components.bosch_buderus_heating.local_polling.inventory import (
    Freshness as LocalFreshness,
)
from custom_components.bosch_buderus_heating.local_polling.policy import candidates
from custom_components.bosch_buderus_heating.local_state import LocalCondition
from custom_components.bosch_buderus_heating.managed_pointt import (
    ManagedPointTCoordinator,
)
from custom_components.bosch_buderus_heating.open_web_api.client import BASIC_INFO_PATH
from custom_components.bosch_buderus_heating.open_web_api.discovery import (
    DiscoveryResult,
)
from custom_components.bosch_buderus_heating.performance import COLLECTIONS
from custom_components.bosch_buderus_heating.plant_inputs import current_plant
from custom_components.bosch_buderus_heating.pointt import (
    Gateway,
    Resource,
    ResourceReference,
)
from custom_components.bosch_buderus_heating.resource_catalog import (
    logical_device_for_path,
    resource_name,
)
from custom_components.bosch_buderus_heating.rrc import ZONE_LIST
from custom_components.bosch_buderus_heating.sensor import _track_resource_sensors
from tests.ha_test_helpers import MockConfigEntry
from tests.helpers.rrc_cloud import cloud_patches, load_tree
from tests.test_derived_values import (
    PUMP_TYPE,
    FakeSelection,
    Plant,
    _stop_coordinators,
    air,
)
from tests.test_first_discovery_partial import (
    DELAY,
    GATEWAY,
    RealClock,
    SlowCloud,
    forget,
    only_first,
    settled,
)
from tests.test_local_only import HOT_GAS as LOCAL_HOT_GAS
from tests.test_local_only import SIGNAL as LOCAL_SIGNAL
from tests.test_local_only import coordinator_with
from tests.test_local_only import number as local_number
from tests.test_local_only import track as local_only_track
from tests.test_local_selection import LOCAL_BINDING
from tests.test_managed_local_plant import CURRENT, plant, reading
from tests.test_managed_pointt import Backend, running, source_for
from tests.test_oa_on2_units import MOD, _local_form, _observation, _plant
from tests.test_open_web_api_discovery import (
    Interrupted,
    MemoryProgress,
    discovery,
    session,
)
from tests.test_open_web_api_provider import build
from tests.test_open_web_api_read_cycle import _offering, _refusing_coordinator

# The fixtures of other modules: the Open Web API session, the stop of
# the coordinators of a Plant.
__all__ = ["_stop_coordinators", "session"]

KINDS = ("heat_pump", "cascade", "hybrid", "boiler")
# The types of the heat sources of each kind of plant (None: no heat pump
# type at all, a real 404).
TYPES: dict[str, tuple[str | None, ...]] = {
    "heat_pump": ("air_water",),
    "cascade": ("air_water", "air_water"),
    "hybrid": ("air_water", "none"),
    "boiler": (None,),
}
# The groups of a central reading and of one of heat source 1 at the end.
GROUPS = {
    "heat_pump": ("Heat pump", "Heat pump"),
    "cascade": ("Heat generator", "Heat pump 1"),
    "hybrid": ("Heat generator", "Heat pump 1"),
    "boiler": ("Heat generator", "Heat generator 1"),
}
CENTRAL = "/heatSources/actualSupplyTemperature"
RETURN = "/heatSources/returnTemperature"
CIRCUIT = "/heatingCircuits/hc1/operationMode"
FACT = re.compile(r"/heatSources/hs\d+/(?:heatPumpType|type)")
NOW = datetime(2026, 12, 30, 6, 0, tzinfo=UTC)
DASH = " \N{EN DASH} "
LOCAL_HOT_GAS_2 = "/heatSources/hs2/refrigerant/hotGasTemp"


def pump_type(number: int) -> str:
    return f"/heatSources/hs{number}/heatPumpType"


def starts(number: int) -> str:
    return f"/heatSources/hs{number}/numberOfStarts"


def flow(number: int) -> str:
    return f"/heatSources/hs{number}/pumpVolumeFlow"


def _value(path: str, value: Any) -> Resource:
    return Resource(path=path, value=value, has_value=True)


def _first_names(
    hass: HomeAssistant, exposures: list[dict[str, Resource]]
) -> dict[str, str]:
    """The name of each path when it was first shown: the one its entity
    is registered with (and its entity ID made from)."""
    entry = MockConfigEntry(domain=DOMAIN, data={})
    entry.add_to_hass(hass)
    namer = BoschBuderusDataUpdateCoordinator(
        hass, AsyncMock(), Gateway(GATEWAY, device_type="k40"), entry
    )
    names: dict[str, str] = {}
    for shown in exposures:
        namer.resources = dict(shown)
        namer.data = {
            path: ResourceSnapshot(resource, True, NOW)
            for path, resource in shown.items()
        }
        for path in shown:
            name = resource_name(path, language="en")
            names.setdefault(path, grouped_entity_name(namer, path, name))
    return names


def _check_groups(names: dict[str, str], kind: str) -> None:
    central, first = GROUPS[kind]
    assert names[CENTRAL].startswith(central + DASH), names[CENTRAL]
    assert names[starts(1)].startswith(first + DASH), names[starts(1)]


# The forms of the unique ID of a registered entity of a path: its key, its
# legacy key (entity_keys.LEGACY_KEYS, a cloud entity of 0.9.5) and the key of
# a local-only sensor.
FORMS = {
    "path": lambda path: semantic_key(path, None),
    "legacy": lambda path: {
        CENTRAL: "gateway:supply_temperature",
        RETURN: "gateway:return_temperature",
    }[path],
    "local_only": lambda path: f"local_only:{semantic_key(path, None)}",
}


def _register(hass: HomeAssistant, entry: Any, *paths: str, form: str = "path") -> None:
    registry = er.async_get(hass)
    for path in paths:
        registry.async_get_or_create(
            "sensor", DOMAIN, f"{GATEWAY}:{FORMS[form](path)}", config_entry=entry
        )


# ------------------------------------------------------------- the facts


def _item(**values: Any) -> Any:
    return SimpleNamespace(
        **{"discovered": False, "read_policy": "normal", "bulk_result": ""} | values
    )


def _listing(*ids: str) -> Resource:
    return Resource(
        path=HEAT_SOURCES,
        references=(
            ResourceReference(CENTRAL),
            *(ResourceReference(f"{HEAT_SOURCES}/{item}") for item in ids),
        ),
    )


def test_the_heat_sources_and_their_types_settle_a_partial_result() -> None:
    """The gate of the app's partial result (``profile_settled``) waits for
    the list of the heat sources and the types of each heat source it lists,
    like for the evidence of a room controller."""
    settle = discovery_partial.profile_settled
    kind = {"/zones": _item(discovered=True), "/gateway": _item(discovered=True)}
    one = {HEAT_SOURCES: _listing("hs1")}
    listed = {**kind, HEAT_SOURCES: _item(discovered=True)}
    # The list of the heat sources asked but not answered.
    pending = {**kind, HEAT_SOURCES: _item(bulk_result="pending")}
    assert not settle(SimpleNamespace(paths=pending), {}, None)
    # Heat source 1 listed, its group not answered yet.
    group = {**listed, "/heatSources/hs1": _item(bulk_result="pending")}
    assert not settle(SimpleNamespace(paths=group), one, None)
    # Its group answered; its types listed, not asked yet.
    asked = {**listed, "/heatSources/hs1": _item(discovered=True)}
    types_open = {**asked, pump_type(1): _item(), "/heatSources/hs1/type": _item()}
    assert not settle(SimpleNamespace(paths=types_open), one, None)
    # Answered: one found, one not found (definite).
    answered = {
        **asked,
        pump_type(1): _item(discovered=True),
        "/heatSources/hs1/type": _item(bulk_result="http_404"),
    }
    assert settle(SimpleNamespace(paths=answered), one, None)
    # A server error leaves a type open.
    failed = {**answered, pump_type(1): _item(bulk_result="http_500")}
    assert not settle(SimpleNamespace(paths=failed), one, None)
    # A group answered without its types: decided.
    assert settle(SimpleNamespace(paths=asked), one, None)
    # Positive evidence of a room controller decides the kind of plant, not
    # the heat sources.
    zone = Resource(path="/zones/zn1", value=1, has_value=True)
    assert not settle(SimpleNamespace(paths=types_open), {**one, zone.path: zone}, None)
    # A second heat source: its types too.
    two = {HEAT_SOURCES: _listing("hs1", "hs2")}
    second = {
        **answered,
        "/heatSources/hs2": _item(discovered=True),
        pump_type(2): _item(),
    }
    assert not settle(SimpleNamespace(paths=second), two, None)
    done = {**second, pump_type(2): _item(discovered=True)}
    assert settle(SimpleNamespace(paths=done), two, None)


def test_open_facts_hold_the_paths_whose_names_they_decide() -> None:
    assert names_waiting(()) == frozenset()
    assert names_waiting((HEAT_SOURCES,)) == {HEAT_SOURCES}
    assert names_waiting((pump_type(2), "/heatingCircuits")) == {HEAT_SOURCES}
    assert names_waiting(("/heatSources/hs3/type",)) == {HEAT_SOURCES}
    assert names_waiting((RETURN, starts(1), "/heatSources/hs1")) == frozenset()
    roots = {HEAT_SOURCES}
    assert waits_for_names(CENTRAL, roots)
    assert waits_for_names(HEAT_SOURCES, roots)
    assert waits_for_names(starts(2), roots)
    assert not waits_for_names("/heatSourcesExtra/a", roots)
    assert not waits_for_names(CIRCUIT, roots)
    assert not waits_for_names(CENTRAL, frozenset())
    # The kind of plant decides every name.
    assert waits_for_names("/system/brand", names_waiting((ZONE_LIST,)))


# ----------------------------------------------------------- Open Web API


def _owa_tree(kind: str) -> dict[str, Resource]:
    tree = {CIRCUIT: _value(CIRCUIT, "auto"), CENTRAL: _value(CENTRAL, 35.0)}
    for number, source_type in enumerate(TYPES[kind], 1):
        tree[starts(number)] = _value(starts(number), 100.0 * number)
        if source_type is not None:
            tree[pump_type(number)] = _value(pump_type(number), source_type)
    return tree


def _owa_runs(
    kind: str, order: str
) -> list[tuple[dict[str, Resource], tuple[str, ...]]]:
    """The runs of the discovery: what each found and what it left open.

    The Open Web API documents only the heat pump type of a heat source. A
    wave in the first run can leave it open (its 404 of a boiler comes with
    the search of missing parts, final) or the folder of the heat sources
    (the central readings are found, the heat sources not).
    """
    tree = _owa_tree(kind)
    facts = {path: item for path, item in tree.items() if FACT.fullmatch(path)}
    rest = {path: item for path, item in tree.items() if path not in facts}
    if order == "facts_first":
        return [(tree, ())]
    if order == "facts_later":
        opened = tuple(pump_type(number) for number in range(1, len(TYPES[kind]) + 1))
        return [(rest, opened), (facts, ())]
    central = {path: tree[path] for path in (CIRCUIT, CENTRAL)}
    later = {path: item for path, item in tree.items() if path not in central}
    return [(central, (HEAT_SOURCES,)), (later, ())]


class _Discovery:
    """Runs one given result after the other; the search of missing parts
    asks what the run before left open."""

    def __init__(self, runs: list[tuple[dict[str, Resource], tuple[str, ...]]]):
        self._runs = list(runs)
        self._open: tuple[str, ...] = ()

    async def async_run(self, fresh: bool = False) -> DiscoveryResult:
        found, self._open = self._runs.pop(0)
        return DiscoveryResult("complete", found=dict(found))

    def open_paths(self) -> tuple[str, ...]:
        return self._open


def _owa_coordinator(
    hass: HomeAssistant,
    runs: list[tuple[dict[str, Resource], tuple[str, ...]]],
    registered: tuple[str, ...] = (),
    form: str = "path",
) -> Any:
    entry = MockConfigEntry(domain=DOMAIN, data={})
    entry.add_to_hass(hass)
    _register(hass, entry, *registered, form=form)
    coordinator = _refusing_coordinator({})
    coordinator.hass = hass
    coordinator._config_entry = entry
    coordinator.gateway = SimpleNamespace(gateway_id=GATEWAY)
    coordinator.view_capabilities = _offering(
        {path for found, _open in runs for path in found}
    )
    coordinator._plan_after_discovery = lambda _resources, _shape: None
    coordinator._discovery = _Discovery(runs)
    return coordinator


async def _owa_exposures(
    hass: HomeAssistant,
    runs: list[tuple[dict[str, Resource], tuple[str, ...]]],
    registered: tuple[str, ...] = (),
    form: str = "path",
) -> tuple[list[dict[str, Resource]], Any]:
    """What the coordinator shows after the first run and each search."""
    coordinator = _owa_coordinator(hass, runs, registered, form)
    shown: dict[str, Resource] = {}
    exposures = []
    for number in range(len(runs)):
        shown |= await coordinator._discover_resources(rediscovery=number > 0)
        exposures.append(dict(shown))
    return exposures, coordinator


@pytest.mark.parametrize("kind", KINDS)
@pytest.mark.parametrize("order", ["facts_later", "folder_later"])
async def test_owa_names_do_not_depend_on_the_order(
    hass: HomeAssistant, kind: str, order: str
) -> None:
    tree = _owa_tree(kind)
    first, _ = await _owa_exposures(hass, _owa_runs(kind, "facts_first"))
    later, coordinator = await _owa_exposures(hass, _owa_runs(kind, order))
    expected = _first_names(hass, first)
    _check_groups(expected, kind)
    # The paths of the heat sources waited for the open facts, the circuit
    # did not; at the end everything is shown, with the names of the order
    # with the facts first.
    assert CIRCUIT in later[0]
    assert CENTRAL not in later[0]
    assert later[-1].keys() == tree.keys()
    assert _first_names(hass, later) == expected
    assert not coordinator._named_later


async def test_owa_a_held_path_is_no_missing_part_and_no_gap(
    hass: HomeAssistant,
) -> None:
    """While it waits a path stays out of the search of missing parts (the
    open fact is in it) and no local reading fills it as a gap; the search
    that answers the fact brings it."""
    _exposures, coordinator = await _owa_exposures(
        hass, _owa_runs("heat_pump", "facts_later")[:1]
    )
    assert set(coordinator.held_for_names) == {CENTRAL, starts(1)}
    coordinator.inventory.expected = lambda _gateway, _origin: {}
    expected = coordinator._expected_resources()
    assert pump_type(1) in expected
    assert CENTRAL not in expected


async def test_owa_a_released_path_shows_its_value_within_its_validity(
    hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The search that answers the facts brings the paths that waited with
    the value found before, shown within its validity from its answer (as
    a value held in a wave, P4); a stored description shows none until its
    own reading answers."""
    _exposures, coordinator = await _owa_exposures(
        hass, _owa_runs("heat_pump", "facts_later")
    )
    # Found from the inventory here (no answer of the running discovery).
    assert coordinator._released == {CENTRAL: None, starts(1): None}
    parent = next(
        item
        for item in type(coordinator).__mro__[1:]
        if "_async_recover_missing" in vars(item)
    )
    monkeypatch.setattr(parent, "_async_recover_missing", AsyncMock())
    coordinator._carried = {}
    coordinator.validity_limit = lambda _snapshot: timedelta(minutes=15)
    now = dt_util.utcnow()
    coordinator._released = {
        CENTRAL: now - timedelta(minutes=5),
        starts(1): now - timedelta(minutes=30),
        RETURN: None,
    }
    snapshots = {
        path: ResourceSnapshot(_value(path, 1.0), True, now)
        for path in (CENTRAL, starts(1), RETURN)
    }
    await coordinator._async_recover_missing(snapshots)
    assert snapshots[CENTRAL].available
    assert snapshots[CENTRAL].last_success == now - timedelta(minutes=5)
    assert not snapshots[starts(1)].available
    assert not snapshots[RETURN].available
    assert snapshots[RETURN].last_error_category == "startup_inventory"
    assert coordinator._released == {}


@pytest.mark.parametrize("form", ["path", "legacy"])
async def test_owa_a_registered_entity_keeps_its_object(
    hass: HomeAssistant, form: str
) -> None:
    """Existing users: an entity registered before keeps its object at once
    (its entity ID is fixed, P3), also one under its legacy key; only new
    ones wait."""
    exposures, _coordinator = await _owa_exposures(
        hass,
        _owa_runs("heat_pump", "facts_later"),
        registered=(CENTRAL,),
        form=form,
    )
    assert CENTRAL in exposures[0]
    assert starts(1) not in exposures[0]
    assert exposures[-1].keys() == _owa_tree("heat_pump").keys()


async def test_owa_a_start_from_the_inventory_holds_while_the_facts_are_open(
    hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The progress of the discovery is stored with its open paths: a new
    start from the stored inventory while a wave left the facts open holds
    the new paths whose names they decide, as the run did; a registered
    entity keeps its object (P3)."""
    # What the wave found; the type of the heat source stayed open.
    tree = _owa_tree("heat_pump")
    tree.pop(pump_type(1))
    coordinator = _owa_coordinator(hass, [(tree, ())], registered=(CENTRAL,))
    coordinator._discovery._open = (pump_type(1),)
    parent = next(
        item
        for item in type(coordinator).__mro__[1:]
        if "start_from_inventory" in vars(item)
    )
    started: dict[str, Resource] = {}
    monkeypatch.setattr(
        parent,
        "start_from_inventory",
        lambda _self, resources, **_options: started.update(resources),
    )
    coordinator.start_from_inventory(
        dict(tree), reason="start_from_inventory", age_seconds=0, seen={}
    )
    assert CIRCUIT in started
    assert CENTRAL in started
    assert starts(1) not in started
    assert set(coordinator.held_for_names) == {starts(1)}
    assert coordinator.names_open == {HEAT_SOURCES}


async def test_owa_a_final_refusal_of_the_type_names_a_heat_generator(
    hass: HomeAssistant,
) -> None:
    """A boiler answers the heat pump type with a final 404: the search
    takes it as final (it is no open path any more) and the paths come with
    the name "Heat generator"; they do not wait for ever."""
    exposures, coordinator = await _owa_exposures(
        hass, _owa_runs("boiler", "facts_later")
    )
    assert CENTRAL not in exposures[0]
    assert exposures[1].keys() == _owa_tree("boiler").keys()
    names = _first_names(hass, exposures)
    assert names[CENTRAL].startswith("Heat generator" + DASH)
    assert not coordinator._named_later


async def test_owa_a_real_wave_leaves_the_heat_sources_open_until_the_search(
    open_web_api: Any, session: Any
) -> None:
    """With the discovery of the Open Web API against its simulation: a
    wave in the first run leaves the heat sources open, which holds their
    names; the next run answers them and nothing waits any more."""
    sim = open_web_api
    plain = await discovery(build(sim, session), sim, MemoryProgress()).async_run()
    groups = sorted(path for path in plain.found if path.startswith(HEAT_SOURCES))
    assert groups, sorted(plain.found)
    known = set(plain.found)
    hidden = {
        path
        for path in sim.gateway.documents
        if not path.startswith("/recordings") and path != BASIC_INFO_PATH
    }
    saved = set(sim.gateway.missing)
    sim.gateway.missing |= hidden
    item = discovery(
        Interrupted(build(sim, session), after=10_000),
        sim,
        MemoryProgress(),
        held=lambda: known,
    )
    assert (await item.async_run()).state == "complete"
    assert names_waiting(item.open_paths()) == {HEAT_SOURCES}
    sim.gateway.missing = saved
    sim.clock.advance(300)
    again = await item.async_run()
    assert {path for path in again.found if path.startswith(HEAT_SOURCES)}, groups
    assert names_waiting(item.open_paths()) == frozenset()


def test_owa_a_held_path_fills_no_gap_with_a_local_reading(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(local_gap_fill, "cloud_form", _local_form)
    observations = {MOD: _observation(MOD, 42.0)}
    cloud = _plant(observations)
    assert list(local_gap_fill.gap_snapshots(cloud, {})) == [MOD]
    cloud.held_for_names = {MOD}
    assert local_gap_fill.gap_snapshots(cloud, {}) == {}


def _local_only_paths(added: list[Any]) -> list[str]:
    return sorted(entity.resource_path for entity in added)


async def test_owa_local_only_sensors_wait_for_the_facts_of_their_names(
    hass: HomeAssistant,
) -> None:
    """R3: while the Open Web API leaves the facts of the names open
    (``names_open``), a new local-only sensor whose name they decide
    waits without an entity and comes with the pass after they are known;
    a reading elsewhere and one of a further heat pump (named "Heat pump
    2" in any order, B2) do not wait."""
    _exposures, owa = await _owa_exposures(
        hass, _owa_runs("heat_pump", "facts_later")[:1]
    )
    assert owa.names_open == {HEAT_SOURCES}
    _exposures, owa = await _owa_exposures(hass, _owa_runs("heat_pump", "facts_later"))
    assert owa.names_open == frozenset()
    coordinator = coordinator_with(
        hass,
        [
            local_number(LOCAL_HOT_GAS, 61.25),
            local_number(LOCAL_HOT_GAS_2, 60.5),
            local_number(LOCAL_SIGNAL, 28.5),
        ],
    )
    coordinator.names_open = frozenset({HEAT_SOURCES})
    added: list[Any] = []
    track_local_only_sensors(
        SimpleNamespace(async_on_unload=lambda _remove: None), coordinator, added.extend
    )
    assert _local_only_paths(added) == [LOCAL_HOT_GAS_2, LOCAL_SIGNAL]
    coordinator.async_update_listeners()
    assert _local_only_paths(added) == [LOCAL_HOT_GAS_2, LOCAL_SIGNAL]
    coordinator.names_open = frozenset()
    coordinator.async_update_listeners()
    assert _local_only_paths(added) == [LOCAL_HOT_GAS, LOCAL_HOT_GAS_2, LOCAL_SIGNAL]
    await coordinator.async_shutdown()


async def test_owa_a_registered_local_only_sensor_keeps_its_object(
    hass: HomeAssistant,
) -> None:
    """Existing users: a local-only sensor registered before keeps its
    object at once while the facts are open (its entity ID is fixed, P3)."""
    coordinator = coordinator_with(hass, [local_number(LOCAL_HOT_GAS, 61.25)])
    er.async_get(hass).async_get_or_create(
        "sensor",
        DOMAIN,
        local_only_unique_id(coordinator.gateway.gateway_id, LOCAL_HOT_GAS),
        config_entry=coordinator.config_entry,
    )
    coordinator.names_open = frozenset({HEAT_SOURCES})
    assert _local_only_paths(local_only_track(coordinator)) == [LOCAL_HOT_GAS]
    await coordinator.async_shutdown()


# ----------------------------------------------------------- local access


def _fact_view(number: int, value: str | None) -> Any:
    """What the local access knows of a heat pump type: read with a value,
    or read and not found."""
    observation = (
        reading(pump_type(number), "stringValue", value) if value is not None else None
    )
    return SimpleNamespace(
        request=request_for_path(pump_type(number)),
        observation=observation,
        problem=None if value is not None else "not_found",
        available=observation is not None,
        freshness=LocalFreshness.FRESH,
        target_interval_seconds=60,
        actual_interval_seconds=None,
    )


def _local_readings(kind: str, *, facts: bool) -> list[Any]:
    found = [
        reading(CURRENT, "floatValue", 21.5, unitOfMeasure="C"),
        reading(RETURN, "floatValue", 30.5, unitOfMeasure="C"),
    ]
    for number, source_type in enumerate(TYPES[kind], 1):
        found.append(
            reading(flow(number), "integerValue", 10 * number, unitOfMeasure="l/min")
        )
        if facts and source_type is not None:
            found.append(reading(pump_type(number), "stringValue", source_type))
    return found


def _local_views(kind: str) -> list[Any]:
    """Every heat pump type the local access documents, answered."""
    types = TYPES[kind]
    return [
        _fact_view(number, types[number - 1] if number <= len(types) else None)
        for number in range(1, 7)
    ]


def _publish(
    runtime: Any, observations: list[Any], views: list[Any], *, searching: bool
) -> None:
    runtime.states[LOCAL_BINDING] = SimpleNamespace(
        condition=LocalCondition.READY,
        current_observations=tuple(observations),
        last_observations=(),
        resources=tuple(views),
        discovery_exhausted=not searching,
    )
    for listener in tuple(runtime.listeners):
        listener()


def _local_shown(coordinator: Any) -> dict[str, Resource]:
    shown = dict(coordinator.resources)
    for path in coordinator.local_plant_sensors():
        shown.setdefault(path, Resource(path=path))
    return shown


async def _local_names(
    hass: HomeAssistant, steps: list[tuple[list[Any], list[Any], bool]], **kwargs: Any
) -> tuple[list[set[str]], dict[str, str]]:
    coordinator, runtime = await plant(hass)
    _register(
        hass,
        coordinator._config_entry,
        *kwargs.get("registered", ()),
        form=kwargs.get("form", "path"),
    )
    seen: list[set[str]] = []
    names: dict[str, str] = {}
    for observations, views, searching in steps:
        _publish(runtime, observations, views, searching=searching)
        shown = _local_shown(coordinator)
        seen.append(set(shown))
        for path in shown:
            names.setdefault(
                path,
                grouped_entity_name(
                    coordinator, path, resource_name(path, language="en")
                ),
            )
    await coordinator.async_release_retention()
    return seen, names


@pytest.mark.parametrize("kind", KINDS)
async def test_local_names_do_not_depend_on_the_order(
    hass: HomeAssistant, kind: str
) -> None:
    """L mode: the local search asks the readings of the heat sources before
    their types. The paths of the heat sources wait until the types are
    answered; the names equal those with the types first."""
    everything = _local_readings(kind, facts=True)
    _first, expected = await _local_names(
        hass, [(everything, _local_views(kind), True)]
    )
    assert expected[RETURN].startswith(GROUPS[kind][0] + DASH), expected[RETURN]
    assert expected[flow(1)].startswith(GROUPS[kind][1] + DASH)
    seen, names = await _local_names(
        hass,
        [
            (_local_readings(kind, facts=False), [], True),
            (everything, _local_views(kind), True),
        ],
    )
    assert CURRENT in seen[0]
    assert RETURN not in seen[0] and flow(1) not in seen[0]
    assert seen[-1] == set(expected)
    assert names == expected


async def test_local_nothing_waits_once_the_search_is_over(
    hass: HomeAssistant,
) -> None:
    """The wait ends with the search: a search that ended without asking a
    type leaves nothing to wait for (the names come from what is known)."""
    readings = _local_readings("heat_pump", facts=False)
    seen, _names = await _local_names(
        hass, [(readings, [], True), (readings, [], False)]
    )
    assert RETURN not in seen[0]
    assert RETURN in seen[1] and flow(1) in seen[1]


@pytest.mark.parametrize("form", list(FORMS))
async def test_local_a_registered_entity_keeps_its_object(
    hass: HomeAssistant, form: str
) -> None:
    """Existing users: the local plant view serves an entity registered
    before at once, in each form of its unique ID (P3)."""
    seen, _names = await _local_names(
        hass,
        [(_local_readings("heat_pump", facts=False), [], True)],
        registered=(RETURN,),
        form=form,
    )
    assert RETURN in seen[0]
    assert flow(1) not in seen[0]


def test_local_the_search_asks_the_facts_of_the_names_first() -> None:
    """Option A (P1, P3): the local search asks every fact of the names
    (``NAME_FACTS``, the facts among its candidates) before any reading
    whose name they decide. A new start builds the same order (and after a
    change of it searches again from the start, ``REVISION``): it knows no
    fact before the running entry does, so it adds no entity that entry
    still holds back (P10a)."""
    order = [request.path for request in candidates()]
    assert fact_paths(order) == set(NAME_FACTS)
    roots = names_waiting(NAME_FACTS)
    named = [
        number
        for number, path in enumerate(order)
        if waits_for_names(path, roots) and path not in NAME_FACTS
    ]
    assert named
    assert max(order.index(path) for path in NAME_FACTS) < min(named)
    assert [request.path for request in candidates()] == order


async def test_local_a_state_without_reads_ends_no_wait(hass: HomeAssistant) -> None:
    """A new start publishes the condition of the local access before its
    first read: a state without reads, whose search counts as ended by
    default. It answers no fact and ends no wait, so the new start adds no
    row the running entry held back (P3, P10a)."""
    readings = _local_readings("heat_pump", facts=False)
    seen, _names = await _local_names(
        hass, [(readings, [], True), ([], [], False), (readings, [], True)]
    )
    assert RETURN not in seen[0]
    assert RETURN not in seen[1] and RETURN not in seen[2]
    assert flow(1) not in seen[2]


# ------------------------------------------------------------------- app


def _copy_group(
    tree: dict[str, Resource], source: str, target: str
) -> dict[str, Resource]:
    """Heat source ``target`` as a copy of ``source``, listed beside it."""

    def moved(path: str) -> str:
        return target + path.removeprefix(source)

    copied = {
        moved(path): replace(
            item,
            path=moved(path),
            references=tuple(
                replace(reference, path=moved(reference.path))
                for reference in item.references
            ),
        )
        for path, item in tree.items()
        if path == source or path.startswith(source + "/")
    }
    listing = tree[HEAT_SOURCES]
    return {
        **tree,
        **copied,
        HEAT_SOURCES: replace(
            listing, references=(*listing.references, ResourceReference(target))
        ),
    }


def _app_tree(kind: str) -> dict[str, Resource]:
    tree = load_tree("captures/k40-cloud-2026-11-05.json")
    if len(TYPES[kind]) > 1:
        tree = _copy_group(tree, "/heatSources/hs1", "/heatSources/hs2")
    for number, source_type in enumerate(TYPES[kind], 1):
        heat_pump = source_type not in (None, "none")
        tree[pump_type(number)] = replace(
            tree[pump_type(number)], value=source_type or "none"
        )
        path = f"/heatSources/hs{number}/type"
        tree[path] = replace(tree[path], value="Heatpump" if heat_pump else "Boiler")
    return tree


def _in_gap(found: dict[str, Resource]) -> bool:
    """A central reading of the heat sources found before the types of a
    heat source the list names."""
    listing = found.get(HEAT_SOURCES)
    if listing is None:
        return False
    central = any(
        path.startswith(HEAT_SOURCES + "/") and logical_device_for_path(path) is None
        for path in found
    )
    groups = [
        reference.path
        for reference in listing.references
        if re.fullmatch(r"/heatSources/hs\d+", reference.path)
    ]
    return central and any(f"{group}/type" not in found for group in groups)


class _TypesHeld(SlowCloud):
    """Holds the block that asks the types of the heat sources until the
    test lets it go: what was shown before it has its entities by then."""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.types_asked = asyncio.Event()
        self.types_released = asyncio.Event()

    async def get_resources_bulk(
        self, gateway_id: str, paths: Any, **kwargs: Any
    ) -> Any:
        if not self.types_released.is_set() and any(
            FACT.fullmatch(path) for path in paths
        ):
            self.types_asked.set()
            await self.types_released.wait()
        return await super().get_resources_bulk(gateway_id, paths, **kwargs)


async def _app_entities(
    hass: HomeAssistant, kind: str, *, partial: bool
) -> tuple[dict[Any, Any], int, list[tuple[bool, bool]]]:
    """The entities at the end of a first discovery: with a partial result
    after every answered block (slow cloud) or none (fast cloud)."""
    cloud = _TypesHeld(
        _app_tree(kind),
        forbidden=set(),
        missing_as_500=False,
        delay=DELAY / 5 if partial else 0,
    )
    if not partial:
        cloud.types_released.set()
    gateway = Gateway(GATEWAY, device_type="k40")
    gaps: list[tuple[bool, bool]] = []
    progress = ManagedPointTCoordinator._discovery_progress

    def watched(self: Any, found: dict[str, Resource]) -> None:
        before = self.discovery_diagnostics.partial_publications
        progress(self, found)
        shown = self.discovery_diagnostics.partial_publications > before
        gaps.append((_in_gap(found), shown))

    with (
        patch.object(discovery_partial, "PARTIAL_AFTER", 0.0 if partial else 3600.0),
        patch.object(ManagedPointTCoordinator, "_discovery_progress", watched),
        cloud_patches(cloud, RealClock(), gateway),
    ):
        async with running(hass, Backend(), configure=only_first) as (
            entry,
            _,
            owner,
            _,
        ):
            await owner.start_platforms()
            if partial:
                # What a partial result showed before the types gets its
                # entities (the platforms add them on their own time).
                await asyncio.wait_for(cloud.types_asked.wait(), 30)
                await asyncio.sleep(DELAY * 5)
                cloud.types_released.set()
            result = await settled(hass, entry, owner, cloud)
            report = source_for(owner, GATEWAY).discovery_diagnostics
            shown = report.partial_publications
    await forget(hass, entry)
    # Home Assistant gives a unique ID it registers again the entity ID it
    # had: the next run starts without that memory.
    er.async_get(hass).deleted_entities.clear()
    return result, shown, gaps


@pytest.mark.usefixtures("socket_enabled", "enable_custom_integrations")
@pytest.mark.parametrize("kind", KINDS)
async def test_app_partial_results_keep_the_entity_ids(
    hass: HomeAssistant, kind: str
) -> None:
    """The app's first discovery with a partial result after each block: the
    central readings of the heat sources come one level before the types of
    the heat sources (a block answers them in between). The entity IDs at
    the end equal those of a discovery shown at once."""
    hass.config.components.add(DOMAIN)
    expected, shown, _gaps = await _app_entities(hass, kind, partial=False)
    assert shown == 0
    ids, shown, gaps = await _app_entities(hass, kind, partial=True)
    assert shown >= 1
    assert ids == expected
    # The order of the app's discovery: a block ends between the two; no
    # partial result is shown there.
    assert any(gap for gap, _shown in gaps), gaps
    assert not any(gap and shown for gap, shown in gaps), gaps


# ------------------------------------------------------- the plant model
# X112: on a hybrid system the gateway's collections count the boiler's heat
# and are named after it; the hot water charge event needs the heat pump's
# own counters then. Both follow the plant model's result, which exists once
# the model has read its stored row. The platforms every access publishes
# through (the coordinators of the app, the Open Web API and the local
# access are all ManagedPointTCoordinator) hold these entities until then.
HYBRID = {
    # As the cloud answers: the type of each heat source.
    "cloud": {
        "/heatSources/hs1/type": "Heatpump",
        PUMP_TYPE: "air_water",
        "/heatSources/hs2/type": "Boiler",
    },
    # As the local access answers: the type of the system.
    "local": {"/system/type": "Hybrid", PUMP_TYPE: "air_water"},
}
# How the access delivers the facts of the model: as readings of the cloud
# (app, Open Web API, KM200) or as local readings (L, OL).
FORMS_OF_FACTS = ("cloud", "local")


class _LocalFacts(FakeSelection):
    """The local access with its readings as the plant model reads them."""

    def local_states(self) -> Any:  # type: ignore[override]
        return (
            SimpleNamespace(
                last_observations=(), current_observations=tuple(self.only.values())
            ),
        )

    def supplement_snapshots(self) -> dict[str, Any]:
        return {}


class _Lifecycle:
    def __init__(self) -> None:
        self.unloads: list[Any] = []

    def async_on_unload(self, listener: Any) -> None:
        self.unloads.append(listener)


def _hybrid(hass: HomeAssistant, freezer: FrozenDateTimeFactory, form: str) -> Plant:
    plant = air(hass, freezer)
    plant.selection = _LocalFacts()
    plant.coordinator.local_selection = plant.selection  # type: ignore[assignment]
    plant.coordinator.resources.pop(PUMP_TYPE)
    plant.coordinator.data.pop(PUMP_TYPE)
    plant.cloud("/dhwCircuits/dhw1/actualTemp", 48.0, unit="°C")
    for path, value in HYBRID[form].items():
        if form == "cloud":
            plant.cloud(path, value)
        else:
            plant.local(path, value)
    return plant


async def _platform_entities(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    form: str,
    *,
    model_first: bool,
) -> tuple[dict[str, str | None], bool, Plant]:
    """The names of the gateway's collections as the platforms add them (the
    name Home Assistant registers), and whether the charge event is added,
    with the plant model's row read before or after the platforms start."""
    plant = _hybrid(hass, freezer, form)
    coordinator = plant.coordinator
    added: dict[str, str | None] = {}
    events: list[Any] = []

    def add(entities: Any, *_args: Any, **_kwargs: Any) -> None:
        for entity in entities:
            if isinstance(entity, DhwChargeEvent):
                events.append(entity)
            elif entity.entity_description.resource_path in COLLECTIONS.values():
                added[entity.unique_id] = entity.name

    read = asyncio.Event()
    load = DerivedStore.async_load

    async def later(self: DerivedStore) -> None:
        await read.wait()
        await load(self)

    if model_first:
        await derived_store(hass).async_load()
    entry = _Lifecycle()
    with patch.object(DerivedStore, "async_load", later):
        if model_first:
            read.set()
        track_dhw_charge_event(entry, coordinator, add)  # type: ignore[arg-type]
        _track_resource_sensors(entry, coordinator, add)  # type: ignore[arg-type]
        read.set()
        await hass.async_block_till_done()
    assert current_plant(coordinator) is not None
    return added, bool(events), plant


@pytest.mark.parametrize(
    "model_first", [True, False], ids=["model_first", "model_later"]
)
@pytest.mark.parametrize("form", FORMS_OF_FACTS)
async def test_the_plant_models_names_do_not_depend_on_the_order(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, form: str, model_first: bool
) -> None:
    """Both orders give the names of a hybrid system (the boiler's heat) and
    the charge event the plant model's result decides."""
    names, event, plant = await _platform_entities(
        hass, freezer, form, model_first=model_first
    )
    assert hybrid_plant(plant.coordinator)
    assert event == charge_capable(plant.coordinator)
    heat = {uid: name for uid, name in names.items() if uid.endswith("_heat_produced")}
    assert len(heat) == len(COLLECTIONS), names
    assert all(
        name is not None and f"{DASH}Boiler{DASH}" in name for name in heat.values()
    ), heat


async def test_the_plant_model_holds_no_registered_entity(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory
) -> None:
    """An entity registered before gets its object at once, with the model
    still reading its row; its ID stays (P3)."""
    plant = _hybrid(hass, freezer, "cloud")
    registry = er.async_get(hass)
    gateway = plant.coordinator.gateway.gateway_id
    unique_id = f"{gateway}:gateway:total_heat_produced"
    registry.async_get_or_create(
        "sensor", DOMAIN, unique_id, config_entry=plant.coordinator.config_entry
    )
    registry.async_get_or_create(
        "event",
        DOMAIN,
        dhw_charge_unique_id(gateway),
        config_entry=plant.coordinator.config_entry,
    )
    first: list[str] = []
    read = asyncio.Event()
    load = DerivedStore.async_load

    async def later(self: DerivedStore) -> None:
        await read.wait()
        await load(self)

    def add(entities: Any, *_args: Any, **_kwargs: Any) -> None:
        first.extend(
            "event" if isinstance(entity, DhwChargeEvent) else entity.unique_id
            for entity in entities
        )

    entry = _Lifecycle()
    with patch.object(DerivedStore, "async_load", later):
        track_dhw_charge_event(entry, plant.coordinator, add)  # type: ignore[arg-type]
        _track_resource_sensors(entry, plant.coordinator, add)  # type: ignore[arg-type]
        assert unique_id in first
        assert "event" in first
        # The rest of the gateway's collections waits for the model.
        assert f"{gateway}:gateway:heating_heat_produced" not in first
        read.set()
        await hass.async_block_till_done()
    assert f"{gateway}:gateway:heating_heat_produced" in first


async def test_the_plant_model_holds_a_reading_found_while_it_reads(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory
) -> None:
    """A collection of the gateway that an update brings while the model
    still reads its row waits as well and comes once the model has its
    result, with the boiler's name; it is not lost."""
    plant = _hybrid(hass, freezer, "cloud")
    coordinator = plant.coordinator
    path = COLLECTIONS["ch"]
    coordinator.resources.pop(path)
    snapshot = coordinator.data.pop(path)
    added: dict[str, str | None] = {}
    read = asyncio.Event()
    load = DerivedStore.async_load

    async def later(self: DerivedStore) -> None:
        await read.wait()
        await load(self)

    def add(entities: Any, *_args: Any, **_kwargs: Any) -> None:
        for entity in entities:
            if entity.entity_description.resource_path == path:
                added[entity.unique_id] = entity.name

    entry = _Lifecycle()
    with patch.object(DerivedStore, "async_load", later):
        _track_resource_sensors(entry, coordinator, add)  # type: ignore[arg-type]
        coordinator.data[path] = snapshot
        coordinator.async_update_listeners()
        assert added == {}
        read.set()
        await hass.async_block_till_done()
    heat = {uid: name for uid, name in added.items() if uid.endswith("_heat_produced")}
    assert heat, f"the reading found while the model read its row never came: {added}"
    assert all(
        name is not None and f"{DASH}Boiler{DASH}" in name for name in heat.values()
    ), heat
