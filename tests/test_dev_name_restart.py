"""DEV-NAME N1 (RV-J8-DEV-NAME): a new start of a local plant view keeps
the names of its registered entities.

Registered entities of the local plant view are objects at once after a
new start (ON-N3, OA-11a-S06), before the local access has read the types
of the heat sources. Their names were worked out without them then ("Heat
generator" instead of "Heat pump" in front, no "(T0)" on a cascade) and
stayed so until the next start. They now take the types known from before
from the plant model's stored row (``plant_inputs.known_heat_source_types``);
a reading wins.

Runs against the mode harness; the plant, keys and identities are
synthetic. A plant with one heat pump: its heat sources 2 to 6 answer as
missing (404).
"""

from __future__ import annotations

import asyncio
import re
from types import SimpleNamespace
from typing import Any, Final

import pytest
from homeassistant.helpers import entity_registry as er

from custom_components.bosch_buderus_heating import device
from custom_components.bosch_buderus_heating.derived_store import (
    _STORE,
    DerivedStore,
    derived_store,
)
from custom_components.bosch_buderus_heating.local_read import (
    ReadProblem,
    ReadResult,
    ReadState,
)
from custom_components.bosch_buderus_heating.plant_inputs import (
    CENTRAL,
    ROW_VERSION,
    known_heat_source_types,
    row_key,
)
from tests.helpers import local_answers
from tests.helpers.mode_harness import GATEWAY_ID, mode_harness

pytestmark = pytest.mark.usefixtures("socket_enabled")

# The heat sources a plant with one heat pump answers as missing.
OTHER_SOURCES: Final = re.compile(r"^/heatSources/hs[2-6](/|$)")
# Long enough for the local search to read the types of the heat sources
# (about one search read per minute on the plant of the harness).
RUN_SECONDS: Final = 7200.0
# Watched after the new start, in steps of WATCH_STEP.
WATCH_SECONDS: Final = 1800.0
WATCH_STEP: Final = 60.0
# After a new start every entity shown before shows a value again by then
# (later, the system supply and return readings of the harness plant lapse
# for a while on 4a267875 as well, before N1).
BACK_SECONDS: Final = 600.0
# The names before the new start that show the types were read.
HEAT_PUMP_NAMES: Final = {1: "Heat pump \N{EN DASH} ", 6: "Heat pump 1 \N{EN DASH} "}


def _names(hass: Any, entry_id: str) -> dict[str, str | None]:
    registry = er.async_get(hass)
    return {
        item.unique_id: item.original_name
        for item in er.async_entries_for_config_entry(registry, entry_id)
    }


def _one_heat_pump(monkeypatch: pytest.MonkeyPatch) -> None:
    original = local_answers.ReadClient.read

    async def read(self: Any, request: Any, **options: Any) -> Any:
        if OTHER_SOURCES.match(request.path):
            self.reads.append(request)
            return ReadResult(request, ReadState.PATH_ERROR, 404, ReadProblem.NOT_FOUND)
        return await original(self, request, **options)

    monkeypatch.setattr(local_answers.ReadClient, "read", read)


async def _new_start_of_home_assistant(
    hass: Any,
    harness: Any,
    monkeypatch: pytest.MonkeyPatch,
    plant_row: dict[str, Any] | None = None,
) -> None:
    """Unload the entry and set it up again with the saved calculated
    values read from their file, as after a new start of Home Assistant:
    reading the file waits (in the executor), so a part of the setup that
    does not wait for it goes on without it. ``plant_row``: the plant row
    the file holds instead of the saved one."""
    store = derived_store(hass)
    entry_id = harness.entry.entry_id
    await hass.config_entries.async_unload(entry_id)
    await hass.async_block_till_done()
    harness.retire_gates()
    await harness.fresh_budget()
    data = store._data()
    if plant_row is not None:
        data["rows"][row_key(GATEWAY_ID)] = plant_row
    await store._store.async_save(data)
    fresh = hass.data[_STORE] = DerivedStore(hass)
    read = fresh._store.async_load

    async def read_file() -> Any:
        await asyncio.sleep(0)
        return await read()

    monkeypatch.setattr(fresh._store, "async_load", read_file)
    await hass.config_entries.async_setup(entry_id)


@pytest.mark.parametrize("pumps", [1, 6])
async def test_dev_name_n1_a_new_start_of_l_keeps_the_names_of_registered_entities(
    hass, enable_custom_integrations, hass_storage, tmp_path, monkeypatch, pumps
) -> None:
    """DEV-NAME-N1: after the types were read, a new start in L changes the
    name of no registered entity, not even before the first reading."""
    if pumps == 1:
        _one_heat_pump(monkeypatch)
    harness = mode_harness(hass, "L", hass_storage=hass_storage, tmp_path=tmp_path)
    async with harness:
        entry_id = harness.entry.entry_id
        await harness.advance(RUN_SECONDS, step=60)
        before = _names(hass, entry_id)
        named = [
            name
            for name in before.values()
            if name and name.startswith(HEAT_PUMP_NAMES[pumps])
        ]
        assert named, "the types of the heat sources were not read before"
        await _new_start_of_home_assistant(hass, harness, monkeypatch)
        changed: dict[str, tuple[str | None, str | None, float]] = {}

        def compare(at: float) -> None:
            for unique_id, name in _names(hass, entry_id).items():
                if unique_id in before and name != before[unique_id]:
                    changed.setdefault(unique_id, (before[unique_id], name, at))

        await hass.async_block_till_done()
        compare(0.0)
        await harness.sources_started()
        compare(0.0)
        watched = 0.0
        while watched < WATCH_SECONDS:
            await harness.advance(WATCH_STEP, step=10)
            watched += WATCH_STEP
            compare(watched)
        assert not changed, sorted(changed.values())[:20]


def _snapshot(value: str) -> Any:
    return SimpleNamespace(resource=SimpleNamespace(value=value))


def _view(read_only: bool, **values: str) -> Any:
    return SimpleNamespace(
        read_only_view=read_only,
        resources={},
        data={path: _snapshot(value) for path, value in values.items()},
    )


def test_dev_name_n1_a_reading_of_the_type_wins_over_the_known_one(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """DEV-NAME-N1 (P4): the types known from before name a heat source only
    while it has no type reading, and only in a view that names before it
    reads (the local plant view)."""
    known = ({}, {"hs1": "air_water", "hs2": "air_water", CENTRAL: "air_water"})
    monkeypatch.setattr(
        device, "known_heat_source_types", lambda _c: (dict(known[0]), dict(known[1]))
    )
    path = "/heatSources/hs1/actualModulation"
    unread = _view(True)
    assert device._is_heat_pump(unread, path, "hs1")
    assert device._heat_source_ids(unread) == {"hs1", "hs2"}
    assert device.known_heat_pump(unread)
    boiler = _view(True, **{"/heatSources/hs1/heatPumpType": "none"})
    assert not device._is_heat_pump(boiler, path, "hs1")
    cloud = _view(False)
    assert not device._is_heat_pump(cloud, path, "hs1")
    assert device._heat_source_ids(cloud) == set()
    assert not device.known_heat_pump(cloud)
    read = _view(
        True,
        **{"/heatSources/hs1/heatPumpType": "none", "/heatSources/hs2/type": "boiler"},
    )
    assert not device.known_heat_pump(read)


async def test_dev_name_n2_a_damaged_plant_row_names_as_without_one(
    hass, enable_custom_integrations, hass_storage, tmp_path, monkeypatch, caplog
) -> None:
    """DEV-NAME-N2 (RV-J8-DEV-NAME): a plant row of its version without valid
    inputs knows no type: a new start in L brings every platform and every
    entity back, named as without a stored row (no KeyError)."""
    _one_heat_pump(monkeypatch)
    harness = mode_harness(hass, "L", hass_storage=hass_storage, tmp_path=tmp_path)
    async with harness:
        entry_id = harness.entry.entry_id
        await harness.advance(RUN_SECONDS, step=60)
        registry = er.async_get(hass)

        def shown() -> set[str]:
            return {
                item.entity_id
                for item in er.async_entries_for_config_entry(registry, entry_id)
                if (state := hass.states.get(item.entity_id)) is not None
                and state.state != "unavailable"
            }

        before = shown()
        assert {entity_id.split(".", 1)[0] for entity_id in before} >= {
            "binary_sensor",
            "event",
        }
        await _new_start_of_home_assistant(
            hass, harness, monkeypatch, plant_row={"v": ROW_VERSION}
        )
        await hass.async_block_till_done()
        await harness.sources_started()
        await harness.advance(BACK_SECONDS, step=10)
        assert not [
            record.getMessage()
            for record in caplog.records
            if "could not be attached" in record.getMessage()
        ]
        assert shown() >= before, sorted(before - shown())


async def test_dev_name_n2_a_damaged_plant_row_knows_no_type(hass) -> None:
    """DEV-NAME-N2: the stored row of its version without inputs, or with
    inputs that are no mapping, gives no types (no KeyError)."""
    store = derived_store(hass)
    await store.async_load()
    view = SimpleNamespace(hass=hass, gateway=SimpleNamespace(gateway_id=GATEWAY_ID))
    for row in ({"v": ROW_VERSION}, {"v": ROW_VERSION, "inputs": []}):
        store._rows[row_key(GATEWAY_ID)] = row
        try:
            types = known_heat_source_types(view)
        except KeyError:
            types = None
        assert types == ({}, {}), row
    store._rows[row_key(GATEWAY_ID)] = {
        "v": ROW_VERSION,
        "inputs": {"heat_pump_types": {"hs1": "air_water"}},
    }
    assert known_heat_source_types(view) == ({}, {"hs1": "air_water"})
