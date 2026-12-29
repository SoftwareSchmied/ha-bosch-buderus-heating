"""Counters keep their origin across the clouds (OA-11c, plan 3.15, B-079)."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from homeassistant.core import HomeAssistant

from custom_components.bosch_buderus_heating.access_types import counter_origin
from custom_components.bosch_buderus_heating.counter_selection import (
    STORAGE_KEY,
    STORAGE_VERSION,
    CounterGuard,
    CounterSourceStore,
    ShownCounter,
    counter_vector,
    legacy_counter_rows,
)
from custom_components.bosch_buderus_heating.managed_pointt import (
    ManagedPointTCoordinator,
)
from tests.helpers import legacy_loader
from tests.test_counter_selection import TOTAL, cloud_energy, snap
from tests.test_local_selection import TARGET

ROW = f"owner|{TARGET}|{TOTAL}"
APP = "pointt"
WEB = "open_web_api"
LOCAL = "k40_local"
BASE = (1000.0, 20.0, 3000.0)


def origins(cloud: str | None, local: str | None = LOCAL):
    return lambda source: cloud if source == "cloud" else local


def stored(hass: HomeAssistant, origin: str | None) -> CounterSourceStore:
    store = CounterSourceStore(hass)
    store.set(
        ROW, ShownCounter("cloud", counter_vector(cloud_energy(*BASE)), origin=origin)
    )
    return store


async def test_a_change_from_the_app_to_the_open_web_api_never_counts_back(
    hass: HomeAssistant,
) -> None:
    """OA-11c-S01 (B-079, plan 3.15; M-15): the app cloud and the Open Web
    API are both "cloud", but a change of the origin is a source change: a
    lower count of the Open Web API leaves a gap (never shown, the row keeps
    the app's count), one not lower takes over and the row names it (an
    entry with the Open Web API has a minor version above 2)."""
    store = stored(hass, APP)
    guard = CounterGuard(store, "owner", TARGET, origin=origins(WEB), legacy=False)
    lower = snap(cloud_energy(990.0, 20.0, 2990.0))
    assert guard.decide(TOTAL, (("cloud", lower),)) is None
    assert guard.blocked == {TOTAL: 1} and guard.shown[TOTAL] == "unavailable"
    assert store.get(ROW).origin == APP
    assert store.get(ROW).values["compressor"] == 1000.0
    higher = snap(cloud_energy(1001.0, 20.0, 3001.0))
    assert guard.decide(TOTAL, (("cloud", higher),)) is higher
    assert guard.switches == {TOTAL: 1}
    row = store.get(ROW)
    assert (row.source, row.origin, row.values["compressor"]) == ("cloud", WEB, 1001.0)


async def test_every_stored_row_names_its_origin(hass: HomeAssistant) -> None:
    """OA-11c-S02 (B-079; M-45): every row a guard of an entry above minor
    version 2 writes carries the adapter of its source in the extra field
    ``origin``; ``source`` stays "cloud" or "local". An entry the released
    versions read (minor version 2 or less, only the app cloud) keeps its
    rows as they were, without ``origin`` (an upgrade changes no stored
    file, test_storage_compat)."""
    store = CounterSourceStore(hass)
    guard = CounterGuard(store, "owner", TARGET, origin=origins(APP), legacy=False)
    reading = snap(cloud_energy(*BASE))
    assert guard.decide(TOTAL, (("cloud", reading),)) is reading
    row = store._data()["counters"][ROW]
    assert (row["source"], row.get("origin")) == ("cloud", APP)
    released = CounterSourceStore(hass)
    legacy = CounterGuard(released, "owner", TARGET, origin=origins(APP))
    assert legacy.decide(TOTAL, (("cloud", reading),)) is reading
    assert "origin" not in released._data()["counters"][ROW]


@pytest.mark.parametrize(("minor", "kept"), [(2, True), (3, False)])
async def test_a_row_without_origin_follows_the_minor_version_of_its_entry(
    hass: HomeAssistant, minor: int, kept: bool
) -> None:
    """OA-11c-S03 (B-079, plan 3.15): a row without ``origin`` (an older
    row, or one an older version wrote back) is from the app cloud in an
    entry of minor version 2 or less, so the app's next reading continues
    it (a small decrease within one source shows as reported); in a newer
    entry its origin is unknown and the next reading counts as a source
    change, so a lower one leaves a gap."""
    store = stored(hass, None)
    entry = SimpleNamespace(minor_version=minor)
    guard = CounterGuard(
        store, "owner", TARGET, origin=origins(APP), legacy=legacy_counter_rows(entry)
    )
    slightly_lower = snap(cloud_energy(999.5, 20.0, 3000.0))
    chosen = guard.decide(TOTAL, (("cloud", slightly_lower),))
    assert (chosen is slightly_lower) is kept
    assert guard.switches == {}
    assert store.get(ROW).origin is None
    higher = snap(cloud_energy(1000.5, 20.0, 3000.5))
    assert guard.decide(TOTAL, (("cloud", higher),)) is higher
    # The older entry keeps writing rows without it, the newer names it.
    assert store.get(ROW).origin == (None if kept else APP)
    assert guard.switches == ({} if kept else {TOTAL: 1})


async def test_the_origin_is_kept_by_the_store_and_ignored_by_released_versions(
    hass: HomeAssistant, hass_storage
) -> None:
    """OA-11c-S04 (B-079, plan 3.15 and 3.18): the store reads ``origin``
    back (a damaged one counts as missing) and writes it beside the fields
    the released versions know; their loaders read the row as before."""
    values = counter_vector(cloud_energy(*BASE))
    other = f"owner|{TARGET}|/heatSources/numberOfStarts"
    data = {
        "counters": {
            ROW: {"source": "cloud", "values": values, "origin": WEB},
            other: {"source": "local", "values": {"value": 9.0}, "origin": 5},
        }
    }
    hass_storage[STORAGE_KEY] = {
        "version": STORAGE_VERSION,
        "minor_version": 1,
        "key": STORAGE_KEY,
        "data": data,
    }
    store = CounterSourceStore(hass)
    await store.async_initialize()
    assert store.get(ROW).origin == WEB
    assert store.get(other).origin is None
    written = store._data()["counters"]
    assert written[ROW]["origin"] == WEB and "origin" not in written[other]
    envelope = {
        "version": STORAGE_VERSION,
        "minor_version": 1,
        "key": STORAGE_KEY,
        "data": {"counters": written},
    }
    for tag in ("v0.9.5", "v0.9.6-beta.1"):
        state, rows = legacy_loader.load_counters(tag, envelope)
        assert state == "ok" and rows[ROW]["source"] == "cloud", tag
        assert rows[ROW]["values"] == values, tag


def test_the_coordinator_names_the_adapter_of_each_source() -> None:
    """OA-11c-S05 (B-079): the guard of a managed cloud coordinator asks
    its own binding for the cloud's origin and the local binding that shows
    the plant for the local one; an unknown adapter names none. Entries of
    minor version 2 or less (or without one) have app-cloud rows."""
    bindings = {"b-local": SimpleNamespace(adapter=LOCAL)}
    runtime = SimpleNamespace(
        plant_access=lambda target_id: SimpleNamespace(local="b-local"),
        snapshot=SimpleNamespace(bindings=bindings),
    )
    coordinator = SimpleNamespace(
        source=SimpleNamespace(
            binding=SimpleNamespace(adapter=WEB, target_id=TARGET),
            connection=SimpleNamespace(runtime=runtime),
        )
    )
    origin = ManagedPointTCoordinator._counter_origin
    assert origin(coordinator, "cloud") == WEB
    assert origin(coordinator, "local") == LOCAL
    bindings.clear()
    assert origin(coordinator, "local") is None
    assert counter_origin(SimpleNamespace(adapter="unknown")) is None
    assert counter_origin(None) is None
    assert legacy_counter_rows(SimpleNamespace(minor_version=2))
    assert not legacy_counter_rows(SimpleNamespace(minor_version=3))
    assert legacy_counter_rows(Mock(spec=[]))
