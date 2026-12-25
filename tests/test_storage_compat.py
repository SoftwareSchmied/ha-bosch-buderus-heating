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

import hashlib
import json
import os
from pathlib import Path
from typing import Any

import pytest

from tests.helpers.old_code_process import TAGS, load_fixture
from tests.helpers.upgrade_cases import CASES, DOMAIN

FROZEN = "2026-12-25T01:00:00+00:00"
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
    from custom_components.bosch_buderus_heating.connection_inventory import (
        ConnectionInventory,
    )
    from custom_components.bosch_buderus_heating.counter_selection import (
        CounterSourceStore,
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
