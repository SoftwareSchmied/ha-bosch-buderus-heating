"""Read order of the local reads after a start (OA-11c, AENDERUNGEN 0f no. 4).

After a start every confirmed path is due at once; of the reads due at the
same time the paths of registered entities go first. Pace, budget and the
order by due time stay as they were.
"""

from __future__ import annotations

from types import SimpleNamespace

from homeassistant.helpers import entity_registry as er

from custom_components.bosch_buderus_heating import managed_local
from custom_components.bosch_buderus_heating.const import DOMAIN
from custom_components.bosch_buderus_heating.local_api.catalog import (
    request_for_path,
)
from custom_components.bosch_buderus_heating.local_plant_view import (
    registered_paths,
)
from custom_components.bosch_buderus_heating.local_polling._data import NAME_FACTS
from custom_components.bosch_buderus_heating.local_polling.inventory import (
    ResourceInventory,
)
from custom_components.bosch_buderus_heating.local_polling.planner import PollPlanner
from custom_components.bosch_buderus_heating.local_read import ReadTrack
from tests.ha_test_helpers import MockConfigEntry
from tests.test_local_polling import no_discovery, success
from tests.test_local_probe import CONTEXT

DATA = ReadTrack.DATA_POINTS
PATHS = (
    "/heatSources/actualSupplyTemperature",
    "/heatSources/returnTemperature",
    "/heatingCircuits/hc1/actualHumidity",
)


def _planner(dues: dict[str, float]) -> PollPlanner:
    inventory = ResourceInventory(CONTEXT.identity)
    planner = PollPlanner(inventory, 0)
    no_discovery(planner)
    for path in PATHS:
        request = request_for_path(path)
        record = inventory.add(request, 0)
        inventory.accept(success(request, 0), 0)
        record.due = dues.get(path, 0)
    return planner


def _order(planner: PollPlanner, now: float) -> list[str]:
    """The paths in the order they are picked, each read done before the
    next one starts (due again a period later)."""
    order = []
    for step in range(len(PATHS)):
        at = now + step
        work = planner.pick(at, DATA)
        assert work is not None
        order.append(work.request.path)
        planner.finish(work, success(work.request, at), at)
    return order


def test_oa_11c_s15_registered_paths_go_first_among_the_reads_due_together():
    """OA-11c-S15 (AENDERUNGEN 0f no. 4): of the reads due at the same time
    the paths of registered entities go first; without them (or before the
    service hands them over) the order is the one of before (by creation);
    a read due earlier still goes before a registered one due later, so the
    order by due time (and with it pace and fairness, #186) stays."""
    plain = _planner({})
    assert _order(plain, 1) == list(PATHS)
    preferred = _planner({})
    preferred.preferred = lambda: frozenset({PATHS[2]})
    assert _order(preferred, 1) == [PATHS[2], PATHS[0], PATHS[1]]
    earlier = _planner({PATHS[2]: 0.5, PATHS[0]: 0.0, PATHS[1]: 0.5})
    earlier.preferred = lambda: frozenset({PATHS[2]})
    assert _order(earlier, 1) == [PATHS[0], PATHS[2], PATHS[1]]


def test_oa_11c_s18_a_registered_path_goes_first_only_until_its_first_read():
    """OA-11c-S18 (AENDERUNGEN 0f no. 4): the preference holds after the
    start, until a registered path has been read once; due together again
    later, the reads keep the order of before (by creation), so the running
    plan is the one of before."""
    planner = _planner({})
    planner.preferred = lambda: frozenset({PATHS[2]})
    assert _order(planner, 1) == [PATHS[2], PATHS[0], PATHS[1]]
    assert planner.read_after_start == set(PATHS)
    for record in planner.inventory.records.values():
        record.due = 1000
    assert _order(planner, 1000) == list(PATHS)


def test_dev_name_the_facts_of_the_names_go_after_the_reads_due_with_them():
    """DEV-NAME (option A, OA-11a-S06): the search asks the facts of the
    names first, but with the read order after a start, of the reads due at
    the same time, they go after the others (also after ones created later,
    and after the paths of registered entities): a start shows the values of
    before first; the entities that wait for the facts are new ones. Without
    the read order (OA-11c-S26) the order of before stays (by creation)."""
    fact = NAME_FACTS[0]
    inventory = ResourceInventory(CONTEXT.identity)
    planner = PollPlanner(inventory, 0)
    no_discovery(planner)
    for created, path in ((0, fact), *((1, path) for path in PATHS)):
        request = request_for_path(path)
        record = inventory.add(request, created)
        inventory.accept(success(request, created), created)
        record.due = 1

    def order(now: float) -> list[str]:
        picked = []
        for step in range(len(PATHS) + 1):
            work = planner.pick(now + step, DATA)
            assert work is not None
            picked.append(work.request.path)
            planner.finish(work, success(work.request, now + step), now + step)
        return picked

    planner.preferred = lambda: frozenset({PATHS[2]})
    assert order(1) == [PATHS[2], PATHS[0], PATHS[1], fact]
    planner.preferred = None
    for record in inventory.records.values():
        record.due = 100
    assert order(100) == [fact, *PATHS]


async def test_oa_11c_s16_the_paths_of_switched_on_registered_entities(hass):
    """OA-11c-S16 (AENDERUNGEN 0f no. 4): the paths the switched-on registry
    entries of one gateway name: a value of a path (and the path itself), a
    local single entity; never a switched-off entry, one of another gateway
    or another entry."""
    entry = MockConfigEntry(domain=DOMAIN, entry_id="entry")
    entry.add_to_hass(hass)
    other = MockConfigEntry(domain=DOMAIN, entry_id="other")
    other.add_to_hass(hass)
    registry = er.async_get(hass)

    def add(unique_id: str, config_entry=entry, **kwargs) -> None:
        registry.async_get_or_create(
            "sensor", DOMAIN, unique_id, config_entry=config_entry, **kwargs
        )

    add("000123:heatSources:actualHeatDemand:values")
    add("000123:local_only:heatingCircuits:hc1:actualHumidity")
    add(
        "000123:heatSources:returnTemperature",
        disabled_by=er.RegistryEntryDisabler.USER,
    )
    add("000999:heatSources:actualModulation")
    add("000123:pool:currentTemp", config_entry=other)
    paths = registered_paths(hass, "entry", "000123")
    assert "/heatSources/actualHeatDemand" in paths
    assert "/heatSources/actualHeatDemand/values" in paths
    assert "/heatingCircuits/hc1/actualHumidity" in paths
    assert "/heatSources/returnTemperature" not in paths
    assert "/heatSources/actualModulation" not in paths
    assert "/pool/currentTemp" not in paths


def test_oa_11c_s17_the_service_gets_the_registered_and_the_noted_paths(
    monkeypatch,
):
    """OA-11c-S17 (AENDERUNGEN 0f no. 4): the read order takes the paths of
    the registry as of the start and those of noted entities not switched
    off, worked out again only when the noted or switched-off paths change."""
    monkeypatch.setattr(managed_local, "registered_paths", lambda *_: frozenset({"/a"}))
    use = SimpleNamespace(noted=frozenset({"/b", "/c"}), disabled=frozenset({"/c"}))
    use.noted_paths = lambda _gateway: use.noted
    use.disabled_paths = lambda _gateway: use.disabled
    source = SimpleNamespace(
        connection=SimpleNamespace(
            factory=SimpleNamespace(hass=None, entry=SimpleNamespace(entry_id="e"))
        )
    )
    preferred = managed_local.LocalSource._preferred_provider(source, use, "000123")
    first = preferred()
    assert first == {"/a", "/b"}
    assert preferred() is first
    use.disabled = frozenset()
    assert preferred() == {"/a", "/b", "/c"}
