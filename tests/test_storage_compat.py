"""Storage compatibility with the released versions (plan 3.18, package R3).

The first part records how today's code writes every stored file the
released versions also read, for the upgrade fixtures of both tags
(characterization, CH-02): the configuration entry, the entity inventory,
the shown counters and the discovery inventory. The digests in
tests/fixtures/storage_compat/today.json were taken with the code before
storage_compat existed; the write paths through storage_compat must give
the same content. Recording again needs BBH_RECORD_STORAGE_COMPAT=1 and one
worker (-n 0); it is only for a deliberate format change.
"""

from __future__ import annotations

import ast
import hashlib
import itertools
import json
import os
import subprocess
import sys
from copy import deepcopy
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import issue_registry as ir
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from custom_components.bosch_buderus_heating import storage_compat
from custom_components.bosch_buderus_heating.config_flow import BoschBuderusConfigFlow
from custom_components.bosch_buderus_heating.configuration import load_configuration
from custom_components.bosch_buderus_heating.connection_inventory import (
    ConnectionInventory,
    RetainedEntity,
    _later_records,
)
from custom_components.bosch_buderus_heating.counter_selection import (
    STORAGE_KEY as COUNTER_KEY,
)
from custom_components.bosch_buderus_heating.counter_selection import (
    CounterSourceStore,
    ShownCounter,
)
from custom_components.bosch_buderus_heating.hybrid_controls import REMINDER_DATE_PATH
from custom_components.bosch_buderus_heating.storage_compat import (
    ADVERTISED_MINOR,
    KNOWN_MAX_MINOR,
    LATER_ENTITIES,
    RULES,
    project_counter_row,
    project_entry,
    project_inventory,
    project_inventory_record,
    required_minor,
)
from tests.helpers import legacy_loader
from tests.helpers.legacy_loader.bosch_buderus_heating import (
    platforms as legacy_platforms,
)
from tests.helpers.legacy_loader.bosch_buderus_heating import (
    store_loaders as legacy_store,
)
from tests.helpers.old_code_process import TAGS, load_fixture, require_tree
from tests.helpers.old_code_process import replay as old_replay
from tests.helpers.upgrade_cases import (
    CASES,
    DOMAIN,
    INVENTORY_WARNING,
    dump,
    load_registries,
    prepare_storage,
    replay,
)
from tests.test_local_flow import supported  # noqa: F401  (local replays)

FROZEN = "2026-12-25T01:00:00+00:00"
NOW = datetime(2026, 12, 25, 1, 0, tzinfo=UTC)
PACKAGE = Path(__file__).parents[1] / "custom_components" / "bosch_buderus_heating"
TODAY = Path(__file__).parent / "fixtures" / "storage_compat" / "today.json"
KINDS = sorted(CASES)
RECORD = os.environ.get("BBH_RECORD_STORAGE_COMPAT") == "1"


def _canonical(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True)


def _digest(value: Any) -> str:
    return hashlib.sha256(_canonical(value).encode()).hexdigest()


def _stored(case: dict[str, Any], part: str) -> tuple[str, Any] | None:
    found = [
        (key, value)
        for key, value in case["storage"].items()
        if key.startswith(f"{DOMAIN}.{part}")
    ]
    return found[0] if found else None


async def written_today(hass, hass_storage, case: dict[str, Any]) -> dict[str, Any]:
    """What the code writes for the files of one case when nothing changes:
    one save of the entry and one save of each side file after loading it."""
    from custom_components.bosch_buderus_heating.configuration_management import (
        ConfigurationManagement,
    )
    from custom_components.bosch_buderus_heating.discovery_inventory import (
        DiscoveryInventory,
    )
    from tests.ha_test_helpers import MockConfigEntry

    (stored,) = case["entries"]
    for key, value in case["storage"].items():
        if key.startswith(f"{DOMAIN}."):
            hass_storage[key] = json.loads(json.dumps(value))
    entry = MockConfigEntry(
        domain=DOMAIN,
        entry_id=stored["entry_id"],
        title=stored["title"],
        unique_id=stored["unique_id"],
        version=stored["version"],
        minor_version=stored["minor_version"],
        data=json.loads(json.dumps(stored["data"])),
        options=json.loads(json.dumps(stored["options"])),
    )
    entry.add_to_hass(hass)
    management = ConfigurationManagement(hass, entry)
    snapshot = management.current()
    management._save(snapshot.to_data(), snapshot.to_options())
    written: dict[str, Any] = {
        "entry": {
            "version": entry.version,
            "minor_version": entry.minor_version,
            "data": json.loads(json.dumps(dict(entry.data))),
            "options": json.loads(json.dumps(dict(entry.options))),
        }
    }
    if (found := _stored(case, "inventory.")) is not None:
        inventory = ConnectionInventory(hass, entry)
        await inventory.load()
        assert inventory.healthy
        await inventory.save()
        written["inventory"] = json.loads(json.dumps(hass_storage[found[0]]["data"]))
    if (found := _stored(case, "counter_sources")) is not None:
        counters = CounterSourceStore(hass)
        await counters.async_initialize()
        await counters.store.async_save(counters._data())
        written["counters"] = json.loads(json.dumps(hass_storage[found[0]]["data"]))
    if (found := _stored(case, "discovery_inventory.")) is not None:
        discovery = DiscoveryInventory(hass, entry.entry_id)
        await discovery.async_load()
        await discovery.store.async_save(discovery._data())
        written["discovery"] = json.loads(json.dumps(hass_storage[found[0]]["data"]))
    return written


def _frozen() -> dict[str, Any]:
    return json.loads(TODAY.read_text(encoding="utf-8"))


@pytest.mark.parametrize("tag", TAGS)
@pytest.mark.parametrize("kind", KINDS)
async def test_todays_write_formats_stay_as_recorded(
    hass, hass_storage, freezer, tag, kind
) -> None:
    """CH-02: for every upgrade fixture the entry, the entity inventory, the
    shown counters and the discovery inventory are written with the content
    recorded before storage_compat (digests in today.json); entry, inventory
    and counters are written as they were stored (L stays L), the entry
    keeps its minor version."""
    freezer.move_to(FROZEN)
    case = load_fixture(tag, kind)
    written = await written_today(hass, hass_storage, case)
    digests = {part: _digest(value) for part, value in written.items()}
    if RECORD:
        recorded = _frozen() if TODAY.exists() else {}
        recorded[f"{tag}/{kind}"] = digests
        TODAY.parent.mkdir(parents=True, exist_ok=True)
        TODAY.write_text(json.dumps(recorded, indent=1, sort_keys=True) + "\n")
        pytest.skip("recorded")
    assert digests == _frozen()[f"{tag}/{kind}"]
    (stored,) = case["entries"]
    entry = written["entry"]
    assert entry["minor_version"] == stored["minor_version"] == 2
    assert entry["options"] == stored["options"]
    assert {**entry["data"], "revision": stored["data"]["revision"]} == stored["data"]
    for part, prefix in (("inventory", "inventory."), ("counters", "counter_sources")):
        if part in written:
            assert written[part] == _stored(case, prefix)[1]["data"], part


def _entry(hass, case: dict[str, Any]):
    from tests.ha_test_helpers import MockConfigEntry

    (stored,) = case["entries"]
    entry = MockConfigEntry(
        domain=DOMAIN,
        entry_id=stored["entry_id"],
        title=stored["title"],
        unique_id=stored["unique_id"],
        version=stored["version"],
        minor_version=stored["minor_version"],
        data=json.loads(json.dumps(stored["data"])),
        options=json.loads(json.dumps(stored["options"])),
    )
    entry.add_to_hass(hass)
    return entry


@pytest.mark.parametrize("tag", TAGS)
@pytest.mark.parametrize("cloud_enabled", [True, False])
async def test_removing_the_cloud_access_marks_a_plant_with_a_local_access(
    hass, tag, cloud_enabled
) -> None:
    """CH-02: removing the cloud access of a plant with a local access marks
    it ``local_plant`` when its cloud binding was switched on, and leaves no
    mark when it was switched off; the read order loses the removed binding
    and the minor version stays."""
    from custom_components.bosch_buderus_heating.configuration_management import (
        ConfigurationManagement,
    )

    entry = _entry(hass, load_fixture(tag, "AL"))
    management = ConfigurationManagement(hass, entry)
    before = management.current()
    (cloud,) = (k for k, c in before.connections.items() if c.kind == "singlekey_cloud")
    (binding,) = (k for k, b in before.bindings.items() if b.connection_id == cloud)
    target = before.bindings[binding].target_id
    if not cloud_enabled:
        management.set_binding_enabled(management.edit(cloud), binding, False)
    after = management.remove(management.edit(cloud))
    options = after.to_options()["targets"][target]
    assert options.get("local_plant") is (True if cloud_enabled else None)
    assert binding not in options["read_order"] and options["read_order"]
    assert entry.minor_version == 2


# --------------------------------------------------------- storage_compat (R3)
def _management(hass, case: dict[str, Any]):
    from custom_components.bosch_buderus_heating.configuration_management import (
        ConfigurationManagement,
    )

    entry = _entry(hass, case)
    return entry, ConfigurationManagement(hass, entry)


def _cloud(snapshot) -> tuple[str, str]:
    (cloud,) = (
        key
        for key, item in snapshot.connections.items()
        if item.kind == "singlekey_cloud"
    )
    (binding,) = (
        key for key, item in snapshot.bindings.items() if item.connection_id == cloud
    )
    return cloud, binding


@pytest.mark.parametrize("tag", TAGS)
@pytest.mark.parametrize("kind", KINDS)
def test_the_projections_are_the_identity_for_todays_files(tag, kind) -> None:
    """CH-02: for every snapshot, inventory record and counter row of the
    upgrade fixtures the projections give back what was stored; the entry
    stays on minor version 2 (ADVERTISED_MINOR), nothing raises it."""
    case = load_fixture(tag, kind)
    (stored,) = case["entries"]
    snapshot = load_configuration(
        stored["entry_id"],
        stored["data"],
        stored["options"],
        version=stored["version"],
        minor_version=stored["minor_version"],
    )
    data, options = snapshot.to_data(), snapshot.to_options()
    assert required_minor(data, options) is None
    assert project_entry(snapshot, deepcopy(data), deepcopy(options), 2) == (
        data,
        options,
        ADVERTISED_MINOR,
    )
    if (found := _stored(case, "inventory.")) is not None:
        records = found[1]["data"]["entities"]
        assert project_inventory(stored["entry_id"], records) == found[1]["data"]
        for record in records:
            assert project_inventory_record(record) == (record, True)
    if (found := _stored(case, "counter_sources")) is not None:
        for row in found[1]["data"]["counters"].values():
            assert project_counter_row(dict(row), {}) == row


def test_the_rules_match_what_the_released_versions_read() -> None:
    """CH-02: the minor versions of K06, the record shape of the entity
    inventory and the counter sources are those of the legacy copy of
    v0.9.5/v0.9.6-beta.1; the flow still advertises minor version 2."""
    assert ADVERTISED_MINOR == BoschBuderusConfigFlow.MINOR_VERSION == 2
    assert legacy_loader.FLOW_MINOR_VERSION == ADVERTISED_MINOR
    assert KNOWN_MAX_MINOR == 3
    assert {
        platform.value for platform in legacy_platforms.PLATFORMS_V0_9_5
    } == storage_compat.INVENTORY_PLATFORMS
    assert storage_compat.INVENTORY_FIELDS == legacy_store._FIELDS
    assert storage_compat.COUNTER_SOURCES == legacy_store.SOURCES


def test_every_rule_names_the_released_versions_that_need_it() -> None:
    """R3-S03: RULES is the basis of the end of the way back (plan 9.4):
    each rule has a unique name, a stored file with a projection and only
    released versions one can go back to."""
    names = [rule.name for rule in RULES]
    assert len(names) == len(set(names))
    assert {rule.stored for rule in RULES} == {
        "entry",
        "inventory",
        "counters",
        "descriptions",
    }
    for rule in RULES:
        assert rule.needed_by and set(rule.needed_by) <= set(storage_compat.RELEASED)
        assert rule.why
    assert {f"v{version}" for version in storage_compat.RELEASED} == set(TAGS)


@pytest.mark.parametrize("tag", TAGS)
def test_the_read_order_names_only_existing_bindings(tag) -> None:
    """CH-02: a save that removes a binding keeps the read order of the
    other bindings in their order (removed accesses, forgotten systems)."""
    case = load_fixture(tag, "AL")
    (stored,) = case["entries"]
    before = load_configuration(
        stored["entry_id"], stored["data"], stored["options"], minor_version=2
    )
    _, binding = _cloud(before)
    data, options = before.to_data(), before.to_options()
    del data["bindings"][binding]
    del options["bindings"][binding]
    (target,) = options["targets"]
    order = [key for key in options["targets"][target]["read_order"] if key != binding]
    _, projected, _ = project_entry(before, data, options, 2)
    assert projected["targets"][target]["read_order"] == order


async def test_the_minor_version_rises_only_with_content_that_needs_it(
    hass, caplog
) -> None:
    """OA-M-16: K06. A save keeps minor version 2 without content of a later
    minor version; a binding role raises the entry to 3, and a later save
    never lowers it. An entry of minor version 3 is no migration and no
    warning; above KNOWN_MAX_MINOR the warning stays."""
    from custom_components.bosch_buderus_heating import async_migrate_entry

    entry, management = _management(hass, load_fixture("v0.9.6-beta.1", "AL"))
    before = management.current()
    cloud, binding = _cloud(before)
    management.set_binding_enabled(management.edit(cloud), binding, False)
    assert entry.minor_version == ADVERTISED_MINOR
    data, options = before.to_data(), before.to_options()
    options["bindings"][binding]["role"] = "reserve"
    management._save(data, options)
    assert entry.minor_version == KNOWN_MAX_MINOR
    assert entry.options["bindings"][binding]["role"] == "reserve"
    management.set_binding_enabled(management.edit(cloud), binding, True)
    assert entry.minor_version == KNOWN_MAX_MINOR
    stored = (dict(entry.data), dict(entry.options), entry.minor_version)
    caplog.clear()
    assert await async_migrate_entry(hass, entry)
    assert (dict(entry.data), dict(entry.options), entry.minor_version) == stored
    assert "saved by a newer version" not in caplog.text
    hass.config_entries.async_update_entry(entry, minor_version=KNOWN_MAX_MINOR + 1)
    assert await async_migrate_entry(hass, entry)
    assert "saved by a newer version" in caplog.text
    assert entry.minor_version == KNOWN_MAX_MINOR + 1


# Home Assistant writes its stores with a JSON encoder that only takes 64-bit
# integers, so no stored file can hold a larger one.
_JSON = st.recursive(
    st.none()
    | st.booleans()
    | st.integers(min_value=-(2**63), max_value=2**63 - 1)
    | st.text(max_size=8),
    lambda children: (
        st.lists(children, max_size=3)
        | st.dictionaries(st.text(max_size=6), children, max_size=3)
    ),
    max_leaves=8,
)
_SETTINGS = settings(
    suppress_health_check=[HealthCheck.function_scoped_fixture, HealthCheck.too_slow]
)
_ENTRIES = itertools.count()


def _with_unknown(case: dict[str, Any], value: Any) -> dict[str, Any]:
    """The case with an unknown field in every record of data and options."""
    case = deepcopy(case)
    (stored,) = case["entries"]
    stored["entry_id"] = f"{stored['entry_id']}-{next(_ENTRIES)}"
    for part in ("data", "options"):
        stored[part]["future"] = deepcopy(value)
        for name in ("connections", "targets", "bindings"):
            for record in stored[part][name].values():
                record["future"] = deepcopy(value)
    return case


def _unknown_kept(part: dict[str, Any], value: Any) -> None:
    assert part["future"] == value
    for name in ("connections", "targets", "bindings"):
        for key, record in part[name].items():
            assert record["future"] == value, (name, key)


@_SETTINGS
@given(value=_JSON)
async def test_unknown_fields_of_the_entry_stay_through_every_save(hass, value) -> None:
    """AR-10, B-024: unknown fields in options.bindings and in every other
    record of the entry stay unchanged through switching a binding, an
    access and the selection off and on and through removing the cloud
    access; the minor version stays."""
    entry, management = _management(
        hass, _with_unknown(load_fixture("v0.9.6-beta.1", "AL"), value)
    )
    before = management.current()
    cloud, binding = _cloud(before)
    (local,) = set(before.connections) - {cloud}
    management.set_binding_enabled(management.edit(cloud), binding, False)
    management.set_enabled(management.edit(local), False)
    management.set_targets_enabled(management.edit(cloud), {binding})
    management.set_enabled(management.edit(local), True)
    for part in (dict(entry.data), dict(entry.options)):
        _unknown_kept(part, value)
    management.remove(management.edit(cloud))
    for part in (dict(entry.data), dict(entry.options)):
        _unknown_kept(part, value)
    assert entry.minor_version == ADVERTISED_MINOR


@_SETTINGS
@given(value=_JSON, foreign=_JSON)
async def test_unknown_fields_and_sources_of_the_counters_stay(
    hass, hass_storage, value, foreign
) -> None:
    """OA-M-20 (B-024, B-025): a row of the shown counters keeps its unknown fields
    when it is read, changed and written; a row of a source this version
    does not know stays as it was until this version sets the same counter;
    a damaged row is skipped, the others stay."""
    case = load_fixture("v0.9.6-beta.1", "A")
    _, stored = _stored(case, "counter_sources")
    stored = deepcopy(stored)
    rows = stored["data"]["counters"]
    first = next(iter(rows))
    owner = first.split("|", 1)[0]
    for row in rows.values():
        row["future"] = deepcopy(value)
    rows[f"{owner}|t|/foreign"] = {"source": "later", "values": {"v": 1}, "x": foreign}
    rows[f"{owner}|t|/damaged"] = {"source": "cloud", "values": "x"}
    hass_storage[COUNTER_KEY] = stored
    store = CounterSourceStore(hass)
    await store.async_initialize()
    store.set(first, ShownCounter("local", {"value": 1e9}))
    written = store._data()["counters"]
    assert written[first] == {
        "source": "local",
        "values": {"value": 1e9},
        "future": value,
    }
    for name, row in rows.items():
        if name not in (first, f"{owner}|t|/damaged"):
            assert written.get(name) == row, name
    assert f"{owner}|t|/damaged" not in written
    store.set(f"{owner}|t|/foreign", ShownCounter("cloud", {"value": 2.0}))
    assert store._data()["counters"][f"{owner}|t|/foreign"] == {
        "source": "cloud",
        "values": {"value": 2.0},
    }


@_SETTINGS
@given(unknown=st.lists(_JSON, max_size=4), value=_JSON)
def test_unknown_records_of_the_entity_inventory_stay(unknown, value) -> None:
    """B-024, B-025: records of later_entities this version cannot use (an
    unknown field, an unknown shape) stay as they were, beside the records
    it writes; readable records of a known target are used."""
    case = load_fixture("v0.9.6-beta.1", "A")
    (entry,) = case["entries"]
    records = _stored(case, "inventory.")[1]["data"]["entities"]
    extended = {**records[0], "future": value}
    later = [*unknown, extended]
    found = _later_records(later, entry["data"]["targets"])
    assert not found.used and found.kept == later
    data = project_inventory(entry["entry_id"], records, found.kept)
    assert data == {
        "owner_id": entry["entry_id"],
        "entities": records,
        LATER_ENTITIES: later,
    }


def _gateway(case: dict[str, Any]) -> str:
    records = _stored(case, "inventory.")[1]["data"]["entities"]
    return str(records[0]["unique_id"]).split(":", 1)[0]


def _date_record(case: dict[str, Any]) -> RetainedEntity:
    """The record of the reminder date of a hybrid plant, as date.py names it."""
    (entry,) = case["entries"]
    binding_id, binding = next(
        (key, item)
        for key, item in entry["data"]["bindings"].items()
        if item["adapter"] == "pointt"
    )
    key = REMINDER_DATE_PATH.strip("/").replace("/", ":")
    unique_id = f"{_gateway(case)}:{key}:control"
    return RetainedEntity(
        "date",
        unique_id,
        binding["target_id"],
        binding_id,
        "pointt",
        unique_id,
        REMINDER_DATE_PATH,
    )


async def test_an_inventory_with_a_date_entity_is_read_by_both_old_loaders(
    hass, hass_storage
) -> None:
    """AR-05: the date entity of 0.9.6 is stored in later_entities, so both
    released loaders read the inventory ("ok", v0.9.5 refused it before);
    the current loader gets the record back, and after 0.9.5 wrote the file
    without later_entities the inventory still loads."""
    case = load_fixture("v0.9.6-beta.1", "A")
    entry = _entry(hass, case)
    key, stored = _stored(case, "inventory.")
    hass_storage[key] = deepcopy(stored)
    inventory = ConnectionInventory(hass, entry)
    await inventory.load()
    date = _date_record(case)
    inventory._entities[("date", date.unique_id)] = date
    await inventory.save()
    written = hass_storage[key]
    assert written["data"]["entities"] == stored["data"]["entities"]
    assert written["data"][LATER_ENTITIES] == [date.to_data()]
    targets = sorted(entry.data["targets"])
    known = sorted(
        (row["platform"], row["unique_id"]) for row in stored["data"]["entities"]
    )
    for tag in TAGS:
        assert legacy_loader.load_inventory(tag, written, entry.entry_id, targets) == (
            "ok",
            known,
        ), tag
    # As written before: the date record among the others.
    before = deepcopy(written)
    before["data"]["entities"].append(before["data"].pop(LATER_ENTITIES)[0])
    assert legacy_loader.load_inventory("v0.9.5", before, entry.entry_id, targets) == (
        "ignored",
        "invalid_inventory",
    )
    restored = ConnectionInventory(hass, entry)
    await restored.load()
    assert restored.healthy and date in restored.entities
    assert len(restored.entities) == len(known) + 1
    hass_storage[key]["data"].pop(LATER_ENTITIES)  # 0.9.5 wrote it again
    again = ConnectionInventory(hass, entry)
    await again.load()
    assert again.healthy and date not in again.entities
    assert len(again.entities) == len(known)


async def test_a_hybrid_inventory_of_beta_1_moves_its_date_record_on_save(
    hass, hass_storage
) -> None:
    """AR-05, OA-M-02 (the one exception to unchanged files): 0.9.6-beta.1
    stored the date record of a hybrid plant among the other records. This
    version loads it, and its first save moves only that record to
    later_entities; every other record stays as it was, in its order. Both
    released loaders then read the inventory, and the current loader gets
    the date record back."""
    case = load_fixture("v0.9.6-beta.1", "A")
    entry = _entry(hass, case)
    key, stored = _stored(case, "inventory.")
    date = _date_record(case).to_data()
    records = stored["data"]["entities"]
    hybrid = deepcopy(stored)
    hybrid["data"]["entities"] = [*records[:5], date, *records[5:]]
    targets = sorted(entry.data["targets"])
    assert (
        legacy_loader.load_inventory("v0.9.6-beta.1", hybrid, entry.entry_id, targets)[
            0
        ]
        == "ok"
    )
    hass_storage[key] = deepcopy(hybrid)
    inventory = ConnectionInventory(hass, entry)
    await inventory.load()
    assert inventory.healthy
    await inventory.save()
    written = hass_storage[key]["data"]
    assert written["entities"] == records
    assert written[LATER_ENTITIES] == [date]
    known = sorted((row["platform"], row["unique_id"]) for row in records)
    for tag in TAGS:
        assert legacy_loader.load_inventory(
            tag, hass_storage[key], entry.entry_id, targets
        ) == ("ok", known), tag
    again = ConnectionInventory(hass, entry)
    await again.load()
    assert again.healthy
    assert ("date", date["unique_id"]) in {
        (item.platform, item.unique_id) for item in again.entities
    }
    assert len(again.entities) == len(records) + 1


async def test_later_records_of_the_inventory_are_read_one_by_one(
    hass, hass_storage
) -> None:
    """AR-05 (B-025): of later_entities, a readable record of a known target is
    used, a record of an unknown target or shape is kept unused and written
    back unchanged; the inventory itself stays healthy."""
    case = load_fixture("v0.9.6-beta.1", "A")
    entry = _entry(hass, case)
    key, stored = _stored(case, "inventory.")
    date = _date_record(case).to_data()
    elsewhere = {**date, "unique_id": "other", "target_id": "target_of_a_later_entry"}
    shaped = {**date, "unique_id": "shaped", "origin": "later"}
    hass_storage[key] = deepcopy(stored)
    hass_storage[key]["data"][LATER_ENTITIES] = [elsewhere, date, shaped, "text"]
    inventory = ConnectionInventory(hass, entry)
    await inventory.load()
    assert inventory.healthy
    assert ("date", date["unique_id"]) in {
        (item.platform, item.unique_id) for item in inventory.entities
    }
    await inventory.save()
    assert hass_storage[key]["data"]["entities"] == stored["data"]["entities"]
    assert hass_storage[key]["data"][LATER_ENTITIES] == [
        date,
        elsewhere,
        shaped,
        "text",
    ]


@pytest.mark.parametrize("tag", TAGS)
@pytest.mark.parametrize("kind", KINDS)
async def test_the_old_loaders_read_every_file_the_current_code_writes(
    hass, hass_storage, freezer, tag, kind
) -> None:
    """AR-05, OA-M-20: the entry, the entity inventory, the discovery
    inventory and the shown counters as the current code writes them are
    read by the loaders of v0.9.5 and v0.9.6-beta.1, every record and row
    included; a counter row with an "origin" beside the known fields is read
    like the others."""
    freezer.move_to(FROZEN)
    case = load_fixture(tag, kind)
    written = await written_today(hass, hass_storage, case)
    (stored,) = case["entries"]
    entry = written["entry"]
    for old in TAGS:
        state, snapshot = legacy_loader.load_entry(
            old,
            stored["entry_id"],
            entry["data"],
            entry["options"],
            version=entry["version"],
            minor_version=entry["minor_version"],
        )
        assert state == "ok", (old, snapshot)
        envelope = {"version": 1, "minor_version": 1, "key": "x"}
        if "inventory" in written:
            rows = legacy_loader.load_inventory(
                old,
                {**envelope, "data": written["inventory"]},
                stored["entry_id"],
                snapshot["targets"],
            )
            assert rows[0] == "ok" and len(rows[1]) == len(
                written["inventory"]["entities"]
            )
        if "discovery" in written:
            found = legacy_loader.load_discovery(
                old, {**envelope, "data": written["discovery"]}, NOW
            )
            assert found[0] == "ok" and found[1], old
        if "counters" in written:
            counters = deepcopy(written["counters"])
            for row in counters["counters"].values():
                row["origin"] = "synthetic-later-origin"
            state, rows = legacy_loader.load_counters(
                old, {**envelope, "data": counters}
            )
            assert state == "ok" and rows.keys() == counters["counters"].keys()
            assert {row["source"] for row in rows.values()} <= {"local", "cloud"}


async def test_counters_written_from_both_sources_are_read_by_the_old_loaders(
    hass, hass_storage
) -> None:
    """OA-M-20: rows this version writes for the cloud and the local access,
    with and without confirmed parts, keep a source the released versions
    read, and an unknown field stays beside them."""
    store = CounterSourceStore(hass)
    await store.async_initialize()
    store.set("o|t|/a", ShownCounter("cloud", {"value": 1.0}))
    store.set(
        "o|t|/b", ShownCounter("local", {"a": 1.0, "b": 2.0}, frozenset("a"), 5.0)
    )
    store._extra["o|t|/a"] = {"origin": "synthetic-later-origin"}
    data = store._data()
    assert data["counters"]["o|t|/a"]["origin"] == "synthetic-later-origin"
    envelope = {"version": 1, "minor_version": 1, "key": "x", "data": data}
    for tag in TAGS:
        state, rows = legacy_loader.load_counters(tag, envelope)
        assert state == "ok"
        assert {key: row["source"] for key, row in rows.items()} == {
            "o|t|/a": "cloud",
            "o|t|/b": "local",
        }


def _date_registry_entry(case: dict[str, Any], date: RetainedEntity) -> dict:
    """A registry entry of the reminder date with a name the user gave it."""
    (entry,) = case["entries"]
    registry = case["storage"]["core.entity_registry"]["data"]["entities"]
    sample = next(
        row
        for row in registry
        if row["config_entry_id"] == entry["entry_id"]
        and row["unique_id"].startswith(f"{_gateway(case)}:")
    )
    return {
        **deepcopy(sample),
        "capabilities": None,
        "device_class": None,
        "entity_category": "config",
        "entity_id": "date.heating_energy_price_reminder",
        "id": "d0d0d0d0d0d0d0d0d0d0d0d0d0d0d0d0",
        "name": "Synthetic reminder name",
        "object_id_base": "Energy price reminder",
        "original_device_class": None,
        "original_name": "Energy price reminder",
        "translation_key": "reminder_date",
        "unique_id": date.unique_id,
        "unit_of_measurement": None,
    }


@pytest.mark.old_code_process
async def test_the_old_code_keeps_an_inventory_with_a_date_entity(
    hass, enable_custom_integrations, hass_storage, request, caplog, freezer
) -> None:
    """AR-05 (OA-M-06 frame): the current code runs the v0.9.6-beta.1 fixture
    of a cloud plant and stores a date entity, as 0.9.6 does for a hybrid
    plant, with a registry entry the user named. v0.9.5 in its own process
    loads the entity inventory without a warning instead of discarding it,
    writes it again without later_entities and keeps the registry entry
    (same entity ID and name, not deleted). Back on this version the
    inventory loads, and the entity set up again under its unique ID gets
    that entity ID and name back."""
    require_tree("v0.9.5")
    case = load_fixture("v0.9.6-beta.1", "A")
    freezer.move_to(FROZEN)
    prepare_storage(hass_storage, case)
    current = await replay(hass, hass_storage, case, request, caplog)
    assert current["state"] == "loaded", current["warnings"]
    (stored,) = case["entries"]
    entry = hass.config_entries.async_get_entry(stored["entry_id"])
    inventory = ConnectionInventory(hass, entry)
    await inventory.load()
    assert inventory.healthy
    date = _date_record(case)
    inventory._entities[("date", date.unique_id)] = date
    await inventory.save()
    written = dump(hass, hass_storage, "A")
    named = _date_registry_entry(case, date)
    written["storage"]["core.entity_registry"]["data"]["entities"].append(named)
    assert _stored(written, "inventory.")[1]["data"][LATER_ENTITIES] == [date.to_data()]
    old = (await hass.async_add_executor_job(old_replay, "v0.9.5", {"A": written}))["A"]
    assert old["state"] == "loaded", old["warnings"]
    assert not [w for w in old["warnings"] if INVENTORY_WARNING in w]
    key, rewritten = _stored(old["dump"], "inventory.")
    assert rewritten["data"]["entities"]
    assert LATER_ENTITIES not in rewritten["data"]
    registry = old["dump"]["storage"]["core.entity_registry"]["data"]
    (kept,) = [
        row for row in registry["entities"] if row["unique_id"] == date.unique_id
    ]
    assert (kept["entity_id"], kept["name"]) == (named["entity_id"], named["name"])
    assert date.unique_id not in {
        row["unique_id"] for row in registry.get("deleted_entities", [])
    }
    # Back on this version.
    hass_storage[key] = deepcopy(rewritten)
    hass_storage["core.entity_registry"] = deepcopy(
        old["dump"]["storage"]["core.entity_registry"]
    )
    await load_registries(hass, old["dump"])
    back = ConnectionInventory(hass, entry)
    await back.load()
    assert back.healthy and date not in back.entities
    again = er.async_get(hass).async_get_or_create(
        "date", DOMAIN, date.unique_id, config_entry=entry
    )
    assert (again.entity_id, again.name) == (named["entity_id"], named["name"])


def _unique_ids(case: dict[str, Any]) -> set[tuple[str, str]]:
    """The (platform, unique id) of each registered entity, without the entry id."""
    (entry,) = case["entries"]
    registry = case["storage"]["core.entity_registry"]
    return {
        (
            row["entity_id"].split(".")[0],
            row["unique_id"].replace(entry["entry_id"], "*"),
        )
        for row in registry["data"]["entities"]
        if row["config_entry_id"] == entry["entry_id"]
    }


@pytest.mark.parametrize("tag", TAGS)
@pytest.mark.parametrize("kind", KINDS)
async def test_an_upgrade_keeps_the_entry_and_the_stored_files(
    hass, enable_custom_integrations, hass_storage, request, caplog, freezer, tag, kind
) -> None:
    """OA-M-01 (v0.9.5) and OA-M-02 (v0.9.6-beta.1): the current code runs
    each fixture for one cycle. The entry stays as stored (version, minor
    version, data, options), no repair and no request_gate file appear, and
    every file the old loaders read stays readable for them. A fixture with
    its runtime files (A, iCom, RRC) gets no new file; from v0.9.6-beta.1
    no new entity and the entity inventory and counters stay as stored; from
    v0.9.5 only entities v0.9.6-beta.1 itself has. L and AL were made
    without runtime files (OA-T0), so their first run creates them."""
    case = load_fixture(tag, kind)
    freezer.move_to(FROZEN)
    prepare_storage(hass_storage, case)
    issues = set(ir.async_get(hass).issues)
    current = await replay(hass, hass_storage, case, request, caplog)
    assert current["state"] == "loaded", current["warnings"]
    (before,) = case["entries"]
    (after,) = current["dump"]["entries"]
    for name in ("version", "minor_version", "data", "options"):
        assert after[name] == before[name], name
    assert set(ir.async_get(hass).issues) == issues
    storage = current["dump"]["storage"]
    assert not [key for key in storage if "request_gate" in key]
    if "core.entity_registry" in case["storage"]:
        assert set(storage) == set(case["storage"])
        new = _unique_ids(current["dump"]) - _unique_ids(case)
        if tag == "v0.9.6-beta.1":
            assert not new
            assert set(current["entity_ids"]) == set(current["entity_ids_before"])
            for part in ("inventory.", "counter_sources"):
                if (found := _stored(case, part)) is not None:
                    assert _stored(current["dump"], part)[1] == found[1], part
        else:
            assert new <= _unique_ids(load_fixture("v0.9.6-beta.1", kind))
    targets = sorted(after["data"]["targets"])
    for old in TAGS:
        if (found := _stored(current["dump"], "inventory.")) is not None:
            state, _ = legacy_loader.load_inventory(
                old, found[1], after["entry_id"], targets
            )
            assert state == "ok", old
        if (found := _stored(current["dump"], "counter_sources")) is not None:
            assert legacy_loader.load_counters(old, found[1])[0] == "ok"
        if (found := _stored(current["dump"], "discovery_inventory.")) is not None:
            assert legacy_loader.load_discovery(old, found[1], NOW)[0] == "ok"


# ------------------------------------------------ module structure (RV-R1a)
def _imports(path: Path) -> list[tuple[ast.ImportFrom, bool]]:
    """Every ``from . import`` of a module and whether it is inside a function."""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    local = {
        id(node)
        for function in ast.walk(tree)
        if isinstance(function, ast.FunctionDef | ast.AsyncFunctionDef)
        for node in ast.walk(function)
    }
    return [
        (node, id(node) in local)
        for node in ast.walk(tree)
        if isinstance(node, ast.ImportFrom) and node.level
    ]


def test_the_access_checks_use_no_private_name_of_the_configuration() -> None:
    """R3-S01 (RV-R1a): access_behaviors imports nothing from configuration.py
    (the shape helpers are public in storage_shape.py), no module imports a
    private name of configuration.py, and configuration.py imports
    access_behaviors at the top, not inside a function."""
    behaviors = _imports(PACKAGE / "access_behaviors.py")
    assert not [node for node, _ in behaviors if node.module == "configuration"]
    assert not [
        node
        for node, _ in _imports(PACKAGE / "storage_shape.py")
        if node.module in ("configuration", "access_behaviors")
    ]
    for path in sorted(PACKAGE.rglob("*.py")):
        for node, _ in _imports(path):
            if node.module == "configuration":
                private = [alias.name for alias in node.names if alias.name[0] == "_"]
                assert not private, (path.name, private)
    configuration = _imports(PACKAGE / "configuration.py")
    assert [
        local for node, local in configuration if node.module == "access_behaviors"
    ] == [False]


def test_storage_shape_and_compat_work_without_home_assistant() -> None:
    """R3-S02: storage_shape, storage_compat and the access checks load and
    project without Home Assistant, aiohttp or a network."""
    script = """
import importlib.abc, pathlib, sys, types
class NoRuntime(importlib.abc.MetaPathFinder):
    def find_spec(self, fullname, path, target=None):
        if fullname.split('.')[0] in ('homeassistant', 'aiohttp'):
            raise AssertionError('imported ' + fullname)
sys.meta_path.insert(0, NoRuntime())
root = pathlib.Path(sys.argv[1])
for name, directory in [('custom_components', root.parent),
                        ('custom_components.bosch_buderus_heating', root)]:
    package = types.ModuleType(name)
    package.__path__ = [str(directory)]
    sys.modules[name] = package
from custom_components.bosch_buderus_heating import storage_compat, storage_shape
from custom_components.bosch_buderus_heating import access_behaviors
row = {'source': 'cloud'}
assert storage_compat.project_counter_row(row, {}) == row
assert access_behaviors.credential_check('k40_local') is not None
"""
    result = subprocess.run(
        [sys.executable, "-c", script, str(PACKAGE)],
        capture_output=True,
        text=True,
        check=False,
        timeout=60,
    )
    assert result.returncode == 0, result.stderr[-2000:]
