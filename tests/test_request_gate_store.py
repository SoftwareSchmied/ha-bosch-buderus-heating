"""OA-2b: the store of the request gate (request_gate_store.py), the access
pause as rows of cloud_pauses and the platform gate of an access
(platform_gate.py).

Stores live in the mocked storage of Home Assistant (hass_storage); a
restart is a new store object reading what the old one wrote. Time comes
from the injected SteadyClock; values and identifiers are synthetic. The
platform gate runs against the simulated Open Web API on 127.0.0.1.
"""

from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
from collections.abc import Iterable
from datetime import timedelta
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest
from homeassistant.const import EVENT_HOMEASSISTANT_FINAL_WRITE
from homeassistant.util import dt as dt_util
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from custom_components.bosch_buderus_heating import cloud_pauses
from custom_components.bosch_buderus_heating.cloud_pauses import (
    GATE_SERVICE,
    CloudPauseStore,
    service_key,
)
from custom_components.bosch_buderus_heating.gcra import BOOK_SLOTS
from custom_components.bosch_buderus_heating.platform_gate import PlatformGate
from custom_components.bosch_buderus_heating.request_gate import (
    SNAPSHOT_VERSION,
    HeldBack,
    Purpose,
    RequestGate,
)
from custom_components.bosch_buderus_heating.request_gate_store import (
    _STORES as GATE_STORES,
)
from custom_components.bosch_buderus_heating.request_gate_store import (
    MAX_ACCESSES,
    MAX_BOOK_ROWS,
    MAX_FOREIGN_ROWS,
    MAX_GATEWAYS,
    MAX_PLANTS,
    STORAGE_KEY,
    CleanupMarker,
    GateBinding,
    RequestGateStore,
    async_sweep_request_gate,
    gateway_digest,
)
from tests.ha_test_helpers import async_fire_time_changed, flush_store
from tests.helpers import privacy_markers
from tests.helpers.fake_clock import SteadyClock
from tests.helpers.old_code_process import TAGS, require_tree
from tests.test_connection_runtime import entry_for
from tests.test_request_gate import GATEWAYS, POLICY, exchange, rate

GW = "100000001"
OTHER = "100000002"
THIRD = "100000003"
ENTRY = "entry-synthetic-1"
CID = "access-synthetic-1"
CID2 = "access-synthetic-2"
TARGET = "plant-synthetic-1"
NAME = "open_web_api"
CLOUD_PAUSES = cloud_pauses.STORAGE_KEY


def envelope(data: Any, version: int = 1, minor: int = 1) -> dict[str, Any]:
    return {
        "version": version,
        "minor_version": minor,
        "key": STORAGE_KEY,
        "data": data,
    }


@pytest.fixture
def clock() -> SteadyClock:
    return SteadyClock()


async def restart(hass: Any, clock: SteadyClock) -> RequestGateStore:
    """New stores of request gate and cloud pauses read what is stored."""
    pauses = CloudPauseStore(hass, wall_clock=clock.time, clock=clock.monotonic)
    hass.data[cloud_pauses._STORES] = pauses
    await pauses.async_initialize()
    store = RequestGateStore(hass, wall_clock=clock.time)
    hass.data[GATE_STORES] = store
    await store.async_initialize()
    return store


def build(
    store: RequestGateStore,
    clock: SteadyClock,
    *,
    gateways: Iterable[str] = (GW,),
    accesses: Iterable[tuple[str, str]] = ((ENTRY, CID),),
) -> tuple[GateBinding, RequestGate]:
    """A gate built from what the store gives back, attached to it."""
    binding = store.bind_gate(NAME, gateways=gateways, accesses=accesses, clock=clock)
    gate = RequestGate(
        POLICY, clock=clock, restored=binding.restored, on_change=binding.changed
    )
    binding.attach(gate)
    return binding, gate


def gate_rows(hass_storage: dict[str, Any]) -> dict[tuple[str, str], float]:
    stored = hass_storage.get(CLOUD_PAUSES)
    if stored is None:
        return {}
    return {
        (row["owner"], row["connection"]): row["remaining"]
        for row in stored["data"]["pauses"]
    }


def stored(hass_storage: dict[str, Any]) -> dict[str, Any]:
    return hass_storage[STORAGE_KEY]["data"]


async def later(hass: Any, seconds: float) -> None:
    """Home Assistant's timers after ``seconds`` (the delayed save)."""
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=seconds))
    await hass.async_block_till_done()


# ------------------------------------------------------------ OA-U-15
async def test_oa_u15_the_format_and_a_restart(hass, hass_storage, clock) -> None:
    """OA-U-15: version 1 of the store: a gateway under a running number,
    named by the hash of its ID only (never the ID), with TAT, quota,
    window, book (96 + 1 slots), pause and cooldowns, and the book of other
    programs (OA-UX2 Teil B: the header stays at 990 while the bucket
    refills); after a restart the gate gets the books and the pause back,
    the state stays "unknown"."""
    store = await restart(hass, clock)
    _, gate = build(store, clock)
    for _ in range(3):
        assert await exchange(gate, headers=rate(990)) == "admitted"
        clock.advance(900)
    assert await exchange(gate, status=429, headers={**rate(0), "Retry-After": "1200"})
    await flush_store(store.store)
    saved = hass_storage[STORAGE_KEY]
    assert (saved["version"], saved["minor_version"]) == (1, 1)
    data = saved["data"]
    assert set(data) == {"gateways", "gates", "accesses", "plants"}
    ((number, record),) = data["gateways"].items()
    assert number == "1"
    assert set(record) == {
        "gate",
        "gateway",
        "updated",
        "tat",
        "quota",
        "window",
        "book",
        "pause_until",
        "cooldowns",
        "foreign",
    }
    assert 0 < len(record["foreign"]) <= MAX_FOREIGN_ROWS
    assert all(len(row) == 2 for row in record["foreign"])
    assert (record["gate"], record["gateway"]) == (NAME, gateway_digest(GW))
    assert record["updated"] == clock.time()
    assert round(record["pause_until"] - clock.time()) == 1200
    assert GW not in json.dumps(saved)
    assert len(record["book"]) <= BOOK_SLOTS * (len(Purpose) + 1) == MAX_BOOK_ROWS
    before = gate.view(GW)
    clock.advance(60)
    store = await restart(hass, clock)
    _, gate = build(store, clock)
    after = gate.view(GW)
    assert before is not None and after is not None
    assert after.book == pytest.approx(before.book)
    assert before.foreign > 0
    assert after.foreign == pytest.approx(before.foreign)
    assert after.unknown
    assert after.paused_until == pytest.approx(clock.time() + 1140, abs=1)
    assert await exchange(gate) == "paused_gateway"


async def test_oa_u15_damaged_unreadable_and_newer_files(
    hass, hass_storage, clock, caplog
) -> None:
    """OA-U-15 (F-53): a damaged record is left out, the rest is read and
    the file stays writable; an unreadable file starts empty and is never
    written; a file of a higher version is never overwritten (a higher minor
    version is read, a higher major version not), with a hint in the
    diagnostics."""
    good = CleanupMarker("0.9.6", clock.time(), "f" * 16).to_data()
    hass_storage[STORAGE_KEY] = envelope(
        {
            "gateways": {"1": {"gate": NAME, "gateway": "xyz"}, "x": []},
            "gates": "nonsense",
            "accesses": {f"{ENTRY}:{CID}": {"epoch": "1"}},
            "plants": {f"{ENTRY}:{TARGET}": good, "broken": good, f"{ENTRY}:b": {}},
            "later": {"kept": True},
        }
    )
    store = await restart(hass, clock)
    assert store.cleanup_marker(ENTRY, TARGET) == CleanupMarker.from_data(good)
    assert store.diagnostics() == {
        "loaded": True,
        "saved": True,
        "writable": True,
        "newer_version": False,
        "unreadable": False,
        "gateways": 0,
        "accesses": 0,
        "plants": 1,
    }
    store.set_permission(ENTRY, CID, 0, "read_only")
    await flush_store(store.store)
    data = stored(hass_storage)
    assert data["plants"] == {f"{ENTRY}:{TARGET}": good}
    assert data["later"] == {"kept": True}
    assert data["accesses"][f"{ENTRY}:{CID}"]["permission"] == "read_only"

    # Unreadable: start empty (the gate is "unknown"), never written.
    hass_storage[STORAGE_KEY] = envelope({"plants": {f"{ENTRY}:{TARGET}": good}})
    kept = json.dumps(hass_storage[STORAGE_KEY])
    store = RequestGateStore(hass, wall_clock=clock.time)
    with patch.object(store.store, "async_load", side_effect=OSError("disk")):
        await store.async_initialize()
    assert "state of the request gate could not be read" in caplog.text
    assert store.diagnostics()["unreadable"] is True
    _, gate = build(store, clock)
    assert gate.view(GW) is None
    assert await exchange(gate, headers=rate(990)) == "admitted"
    store.set_cleanup_marker(ENTRY, "new", CleanupMarker("0.9.6", 1.0, "a"))
    await later(hass, 61)
    assert json.dumps(hass_storage[STORAGE_KEY]) == kept

    for version, minor, readable in ((1, 2, True), (2, 1, False)):
        hass_storage[STORAGE_KEY] = envelope(
            {"plants": {f"{ENTRY}:{TARGET}": good}, "future": [1]}, version, minor
        )
        kept = json.dumps(hass_storage[STORAGE_KEY])
        store = await restart(hass, clock)
        assert store.diagnostics()["newer_version"] is True
        assert store.diagnostics()["writable"] is False
        assert (store.cleanup_marker(ENTRY, TARGET) is not None) is readable
        _, gate = build(store, clock)
        assert await exchange(gate, status=429, headers={}) == "admitted"
        store.set_permission(ENTRY, CID, 0, "read_write")
        store.set_cleanup_marker(ENTRY, TARGET, None)
        await store.async_remove_owner(ENTRY)
        await later(hass, 61)
        assert json.dumps(hass_storage[STORAGE_KEY]) == kept, (version, minor)


async def test_oa_u15_the_limits_of_each_section(hass, hass_storage, clock) -> None:
    """OA-U-15 (NFR-KO-02): at most 64 gateways (those used last), 64
    accesses and 256 plants; a book of 96 + 1 slots per purpose."""
    store = await restart(hass, clock)
    gateways = [f"1000{number:05d}" for number in range(MAX_GATEWAYS + 6)]
    _, gate = build(store, clock, gateways=gateways)
    for gateway in gateways:
        assert await exchange(gate, scope=gateway, headers=rate(999)) == "admitted"
        clock.advance(1)
    for number in range(MAX_ACCESSES + 3):
        store.set_permission(ENTRY, f"access-{number}", 0, "read_write")
    for number in range(MAX_PLANTS + 3):
        store.set_cleanup_marker(ENTRY, f"plant-{number}", CleanupMarker("v", 1.0, "f"))
    await flush_store(store.store)
    data = stored(hass_storage)
    assert len(data["gateways"]) == MAX_GATEWAYS
    digests = {record["gateway"] for record in data["gateways"].values()}
    assert digests == {gateway_digest(gateway) for gateway in gateways[6:]}
    assert len(data["accesses"]) == MAX_ACCESSES
    assert len(data["plants"]) == MAX_PLANTS
    # More than a day of reads every quarter of an hour for three purposes.
    store = await restart(hass, clock)
    _, gate = build(store, clock, gateways=[GW])
    for _ in range(BOOK_SLOTS + 10):
        for purpose in (Purpose.POLL_CORE, Purpose.POLL_SETTINGS, Purpose.WRITE):
            assert await exchange(gate, purpose=purpose, headers=rate(990)) == (
                "admitted"
            )
        clock.advance(900)
    await flush_store(store.store)
    (record,) = (
        item
        for item in stored(hass_storage)["gateways"].values()
        if item["gateway"] == gateway_digest(GW)
    )
    assert BOOK_SLOTS <= len(record["book"]) <= 3 * BOOK_SLOTS


async def test_oa_u15_the_book_is_saved_within_a_minute(
    hass, hass_storage, clock
) -> None:
    """OA-U-15 (M-03, Plan 3.7 "Persistenz"): the book reaches the file at
    most 60 s after a request, also while requests keep coming (a later one
    never pushes the write out); a pause at once, also when a change of the
    book follows it; nothing before the first content (D14)."""
    store = await restart(hass, clock)
    binding, gate = build(store, clock)
    with patch.object(
        store.store, "async_delay_save", wraps=store.store.async_delay_save
    ) as delay:
        binding.changed(True)
        binding.changed(False)
        await later(hass, 61)
    assert not delay.called  # not even a write that is removed again
    assert STORAGE_KEY not in hass_storage
    assert await exchange(gate, headers=rate(999)) == "admitted"
    await later(hass, 30)
    assert STORAGE_KEY not in hass_storage
    clock.advance(30)
    assert await exchange(gate, purpose=Purpose.POLL_SETTINGS, headers=rate(998)) == (
        "admitted"
    )
    await later(hass, 61)
    assert STORAGE_KEY in hass_storage
    book = stored(hass_storage)["gateways"]["1"]["book"]
    assert sorted(row[1] for row in book) == ["poll_core", "poll_settings"]
    clock.advance(30)
    assert await exchange(gate, status=429, headers={**rate(0), "Retry-After": "600"})
    await later(hass, 1)
    assert stored(hass_storage)["gateways"]["1"]["pause_until"] is not None


# ------------------------------------------------------------ OA-F-09
async def test_oa_f09_a_429_without_header_pauses_every_access_in_cloud_pauses(
    hass, hass_storage, clock
) -> None:
    """OA-F-09 (Plan 3.7 step 2, 3.13, INV-33): a 429 without a rate limit
    header pauses every access of the gate: one row in cloud_pauses per
    access (not in the store of the gate), 300 s doubled up to 1 h; the
    pause and its step outlive a restart."""
    store = await restart(hass, clock)
    accesses = ((ENTRY, CID), (ENTRY, CID2))
    _, gate = build(store, clock, accesses=accesses)
    keys = [service_key(key, GATE_SERVICE) for key in accesses]
    lengths: list[int] = []
    for _ in range(6):
        if lengths:
            clock.advance(lengths[-1] + 1)
        assert await exchange(gate, status=429, headers={}) == "admitted"
        await later(hass, 1)
        rows = gate_rows(hass_storage)
        assert set(rows) == set(keys)
        assert len(set(rows.values())) == 1
        lengths.append(round(rows[keys[0]]))
    assert lengths == [300, 600, 1200, 2400, 3600, 3600]
    assert all(
        record["pause_until"] is None
        for record in stored(hass_storage)["gateways"].values()
    )
    assert stored(hass_storage)["gates"][NAME]["backoff_step"] == 6
    # A restart: the rest of the pause, and the next 429 stays at 1 h.
    clock.advance(600)
    store = await restart(hass, clock)
    _, gate = build(store, clock, accesses=accesses)
    assert await exchange(gate, scope=OTHER) == "paused_access"
    paused = gate.paused_until(OTHER)
    assert paused is not None and round(paused - clock.time()) == 3000
    clock.advance(3001)
    assert await exchange(gate, status=429, headers={}) == "admitted"
    await later(hass, 1)
    assert round(gate_rows(hass_storage)[keys[1]]) == 3600


async def test_oa_2b_s01_a_reload_keeps_the_state_without_a_file(
    hass, hass_storage, clock
) -> None:
    """OA-2b-S01: an entry that unloads detaches the gate; built again in the
    same run it gets book and access pause back; a second gate under the
    same name at the same time is refused."""
    store = await restart(hass, clock)
    binding, gate = build(store, clock)
    with pytest.raises(RuntimeError):
        store.bind_gate(NAME, clock=clock)
    assert await exchange(gate, headers=rate(999)) == "admitted"
    assert await exchange(gate, status=429, headers={}) == "admitted"
    binding.detach()
    hass_storage.clear()
    again, gate = build(store, clock)
    assert again is binding
    view = gate.view(GW)
    assert view is not None and view.book == {"poll_core": 2.0}
    assert await exchange(gate, scope=OTHER) == "paused_access"
    clock.advance(301)
    assert await exchange(gate, status=429, headers={}) == "admitted"
    await later(hass, 1)
    rows = gate_rows(hass_storage)
    assert set(rows) == {service_key((ENTRY, CID), GATE_SERVICE)}
    assert round(next(iter(rows.values()))) == 600


# ------------------------------------------------------------ OA-M-18
@pytest.mark.usefixtures("enable_custom_integrations")
async def test_oa_m18_removing_an_access_or_the_entry_clears_its_state(
    hass, hass_storage, clock
) -> None:
    """OA-M-18 (FR-34): an access removed: its section and its row in
    cloud_pauses go, the plant marker stays; the entry removed (through
    Home Assistant, never loaded): accesses, plants and rows of the entry
    go, another entry keeps its own."""
    entry, cloud, target = entry_for(hass)
    owner = entry.entry_id
    store = await restart(hass, clock)
    accesses = ((owner, cloud), (owner, CID2), ("other-entry", CID))
    _, gate = build(store, clock, accesses=accesses)
    assert await exchange(gate, status=429, headers={}) == "admitted"
    for key in accesses:
        store.set_permission(*key, 0, "read_write")
    store.set_cleanup_marker(owner, target, CleanupMarker("v", clock.time(), "f"))
    store.set_cleanup_marker("other-entry", "t", CleanupMarker("v", clock.time(), "f"))
    await later(hass, 61)
    assert len(gate_rows(hass_storage)) == 3

    await store.async_remove_access(owner, CID2)
    await later(hass, 1)
    assert f"{owner}:{CID2}" not in stored(hass_storage)["accesses"]
    assert f"{owner}:{target}" in stored(hass_storage)["plants"]
    assert service_key((owner, CID2), GATE_SERVICE) not in gate_rows(hass_storage)

    await hass.config_entries.async_remove(owner)
    await hass.async_block_till_done()
    await later(hass, 1)
    data = stored(hass_storage)
    assert list(data["accesses"]) == [f"other-entry:{CID}"]
    assert list(data["plants"]) == ["other-entry:t"]
    assert set(gate_rows(hass_storage)) == {
        service_key(("other-entry", CID), GATE_SERVICE)
    }


# ------------------------------------------------------------ OA-M-19
async def test_oa_m19_orphans_are_removed_at_the_start(
    hass, hass_storage, clock
) -> None:
    """OA-M-19 (NFR-LE-06): at the start, sections of entries, accesses and
    plants that no longer exist go, and so do access pause rows of the gate
    without their access; rows of other services and the sections of an
    entry that cannot be read stay; a gateway expires 24 h after its last
    update. The start of the integration runs the sweep."""
    entry, cloud, target = entry_for(hass)
    owner = entry.entry_id
    marker = CleanupMarker("v", clock.time(), "f").to_data()
    access = {"epoch": 0, "permission": "read_write", "progress": {}}
    hass_storage[STORAGE_KEY] = envelope(
        {
            "gateways": {
                "1": {
                    "gate": NAME,
                    "gateway": gateway_digest(GW),
                    "updated": clock.time() - 60,
                    "tat": None,
                    "quota": 1000,
                    "window": 86400.0,
                    "book": [[clock.time() - 60, "poll_core", 1.0]],
                    "pause_until": None,
                    "cooldowns": {},
                },
            },
            "accesses": {
                f"{owner}:{cloud}": access,
                f"{owner}:removed": access,
                f"gone-entry:{cloud}": access,
            },
            "plants": {f"{owner}:{target}": marker, f"{owner}:removed": marker},
        }
    )
    row = {"remaining": 600, "saved_at": clock.time()}
    hass_storage[CLOUD_PAUSES] = {
        "version": 1,
        "key": CLOUD_PAUSES,
        "data": {
            "pauses": [
                {"owner": owner, "connection": f"{cloud}:{GATE_SERVICE}", **row},
                {"owner": owner, "connection": f"removed:{GATE_SERVICE}", **row},
                {"owner": "gone-entry", "connection": f"x:{GATE_SERVICE}", **row},
                {"owner": "gone-entry", "connection": "x:bacon", **row},
            ]
        },
    }
    store = await restart(hass, clock)
    await async_sweep_request_gate(hass)
    await later(hass, 1)
    data = stored(hass_storage)
    assert list(data["accesses"]) == [f"{owner}:{cloud}"]
    assert list(data["plants"]) == [f"{owner}:{target}"]
    assert set(gate_rows(hass_storage)) == {
        (owner, f"{cloud}:{GATE_SERVICE}"),
        ("gone-entry", "x:bacon"),
    }
    assert store.diagnostics()["gateways"] == 1
    # The gateway expires 24 h after its last update.
    hass_storage[STORAGE_KEY]["data"]["gateways"]["1"]["updated"] -= 86400
    store = await restart(hass, clock)
    assert store.diagnostics()["gateways"] == 0
    # An entry whose accesses and plants cannot be read keeps its sections.
    hass.config_entries.async_update_entry(entry, data={"targets": "broken"})
    store = await restart(hass, clock)
    store.set_permission(owner, "unreadable", 0, "read_only")
    store.set_cleanup_marker(owner, "unreadable", CleanupMarker("v", 1.0, "f"))
    await async_sweep_request_gate(hass)
    assert store.permission(owner, "unreadable", 0) == "read_only"
    assert store.cleanup_marker(owner, "unreadable") is not None
    # The start of the integration runs the sweep, before any entry.
    from contextlib import ExitStack

    from custom_components.bosch_buderus_heating import async_setup
    from tests.test_entry import _setup_stores

    sweep = AsyncMock()
    with ExitStack() as stack:
        for item in _setup_stores([], []):
            stack.enter_context(item)
        stack.enter_context(
            patch(
                "custom_components.bosch_buderus_heating.async_sweep_request_gate",
                sweep,
            )
        )
        assert await async_setup(hass, {})
    sweep.assert_awaited_once_with(hass)


async def test_oa_m19_a_failing_sweep_never_stops_the_start(hass, caplog) -> None:
    """OA-M-19: an unexpected error of the sweep is logged by its class and
    never stops the start."""
    store = RequestGateStore(hass)
    hass.data[GATE_STORES] = store
    with patch.object(store, "async_sweep", side_effect=RuntimeError("boom")):
        await async_sweep_request_gate(hass)
    assert "could not be removed" in caplog.text
    assert "RuntimeError" in caplog.text


# ------------------------------------------------------------ accesses, plants
async def test_oa_2b_s02_permission_and_progress_per_epoch(
    hass, hass_storage, clock
) -> None:
    """OA-2b-S02 (Plan 3.13, 3.17): the permission of an access is saved at
    once, the discovery progress per gateway (by hash) at most 60 s later;
    a new epoch drops both, also under the same key."""
    store = await restart(hass, clock)
    assert store.permission(ENTRY, CID, 0) == "unknown"
    store.set_permission(ENTRY, CID, 0, "read_write")
    await later(hass, 1)
    access = stored(hass_storage)["accesses"][f"{ENTRY}:{CID}"]
    assert access == {"epoch": 0, "permission": "read_write", "progress": {}}
    store.set_discovery_progress(ENTRY, CID, 0, GW, ["/system", "/dhwCircuits"])
    await later(hass, 1)
    assert stored(hass_storage)["accesses"][f"{ENTRY}:{CID}"]["progress"] == {}
    await later(hass, 61)
    progress = stored(hass_storage)["accesses"][f"{ENTRY}:{CID}"]["progress"]
    assert progress == {gateway_digest(GW): ["/system", "/dhwCircuits"]}
    store = await restart(hass, clock)
    assert store.discovery_progress(ENTRY, CID, 0, GW) == ("/system", "/dhwCircuits")
    assert store.discovery_progress(ENTRY, CID, 0, OTHER) == ()
    assert store.permission(ENTRY, CID, 1) == "unknown"
    assert store.permission(ENTRY, CID, 0) == "unknown"
    assert store.discovery_progress(ENTRY, CID, 0, GW) == ()
    await later(hass, 61)
    # A getter never saves (RV-OA-2b K2); the next write takes it along.
    assert STORAGE_KEY in hass_storage
    assert f"{ENTRY}:{CID}" in stored(hass_storage)["accesses"]
    store.set_permission(ENTRY, CID2, 1, "read_only")
    await later(hass, 1)
    assert list(stored(hass_storage)["accesses"]) == [f"{ENTRY}:{CID2}"]
    with pytest.raises(ValueError):
        store.set_permission(ENTRY, CID, 1, "admin")
    with pytest.raises(ValueError):
        store.set_discovery_progress(ENTRY, CID, 1, GW, ["x" * 300])


async def test_oa_2b_s03_the_cleanup_marker_of_a_plant(
    hass, hass_storage, clock
) -> None:
    """OA-2b-S03 (Plan 3.16 rule 5, D14): a new E16 marker is saved at once,
    an update at most 60 s later; format 1 round trip; it stays over a new
    epoch and the removal of an access and goes with its entry; without a
    marker no file, and with the last content the file goes."""
    store = await restart(hass, clock)
    assert store.cleanup_marker(ENTRY, TARGET) is None
    store.set_cleanup_marker(ENTRY, TARGET, None)
    await later(hass, 61)
    assert STORAGE_KEY not in hass_storage
    marker = CleanupMarker("0.9.6", clock.time(), "ab" * 8)
    store.set_cleanup_marker(ENTRY, TARGET, marker)
    await later(hass, 1)
    assert stored(hass_storage)["plants"][f"{ENTRY}:{TARGET}"] == {
        "format": 1,
        "version": "0.9.6",
        "last_seen": clock.time(),
        "fingerprint": "ab" * 8,
        "first_finding": None,
    }
    seen = CleanupMarker("0.9.6", clock.time() + 3600, "ab" * 8, clock.time())
    store.set_cleanup_marker(ENTRY, TARGET, seen)
    await later(hass, 1)
    assert stored(hass_storage)["plants"][f"{ENTRY}:{TARGET}"]["first_finding"] is None
    await later(hass, 61)
    store.set_permission(ENTRY, CID, 0, "read_write")
    assert store.permission(ENTRY, CID, 5) == "unknown"
    await store.async_remove_access(ENTRY, CID)
    store = await restart(hass, clock)
    assert store.cleanup_marker(ENTRY, TARGET) == seen
    with pytest.raises(ValueError):
        store.set_cleanup_marker(ENTRY, TARGET, CleanupMarker("", 1.0, "f"))
    await store.async_remove_owner(ENTRY)
    assert STORAGE_KEY not in hass_storage
    assert store.diagnostics()["saved"] is False


async def test_oa_2b_s04_no_identifier_in_the_files(hass, hass_storage, clock) -> None:
    """OA-2b-S04 (NFR-SI-03, Plan 8.1 privacy channels): the gateway ID
    appears in neither the store of the gate nor in cloud_pauses, also not
    as the key of a discovery progress."""
    mark = "100000999"
    store = await restart(hass, clock)
    _, gate = build(store, clock, gateways=[mark])
    assert await exchange(gate, scope=mark, headers=rate(990)) == "admitted"
    assert await exchange(gate, scope=mark, status=429, headers={}) == "admitted"
    store.set_discovery_progress(ENTRY, CID, 0, mark, ["/system"])
    await later(hass, 61)
    channels = {
        "request_gate": privacy_markers.request_gate_channel(hass_storage),
        "cloud_pauses": privacy_markers.cloud_pauses_channel(hass_storage),
    }
    assert gateway_digest(mark) in channels["request_gate"]
    assert GATE_SERVICE in channels["cloud_pauses"]
    privacy_markers.assert_no_markers(channels, mark)


async def test_oa_2b_s05_a_gateway_expires_a_day_after_its_last_update(
    hass, hass_storage, clock
) -> None:
    """OA-2b-S05 (Plan 3.17 "Lebenszyklus"): a gateway no gate holds any
    more expires 24 h after its last update; one a gate holds stays."""
    store = await restart(hass, clock)
    binding, gate = build(store, clock, gateways=[GW, OTHER])
    assert await exchange(gate, headers=rate(990)) == "admitted"
    assert await exchange(gate, scope=OTHER, headers=rate(990)) == "admitted"
    binding.detach()
    clock.advance(23 * 3600)
    store.set_permission(ENTRY, CID, 0, "read_write")
    await flush_store(store.store)
    assert len(stored(hass_storage)["gateways"]) == 2
    _, gate = build(store, clock, gateways=[GW])
    clock.advance(3600 + 1)
    store.set_permission(ENTRY, CID, 0, "read_only")
    await flush_store(store.store)
    gateways = stored(hass_storage)["gateways"]
    assert [record["gateway"] for record in gateways.values()] == [gateway_digest(GW)]


# Home Assistant writes its stores with a JSON encoder that only takes 64-bit
# integers, so no stored file can hold a larger one.
_JSON = st.recursive(
    st.none()
    | st.booleans()
    | st.integers(min_value=-(2**63), max_value=2**63 - 1)
    | st.floats(allow_nan=False, allow_infinity=False)
    | st.text(max_size=8),
    lambda children: (
        st.lists(children, max_size=3)
        | st.dictionaries(st.text(max_size=6), children, max_size=3)
    ),
    max_leaves=10,
)
_SECTION = st.sampled_from(["gateways", "gates", "accesses", "plants"])


@settings(
    suppress_health_check=[HealthCheck.function_scoped_fixture, HealthCheck.too_slow]
)
@given(
    data=st.dictionaries(_SECTION, _JSON, max_size=4),
    version=st.sampled_from([(1, 1), (1, 2), (2, 1)]),
)
async def test_oa_2b_s06_any_stored_content_starts_and_newer_stays(
    hass, hass_storage, data, version
) -> None:
    """OA-2b-S06 (B-025, OA-U-15): whatever a file holds, the store loads
    without an error, gives a gate back without an error and saves only
    what it reads again; a file of a higher version stays unchanged."""
    clock = SteadyClock()
    hass_storage[STORAGE_KEY] = envelope(data, *version)
    kept = json.dumps(hass_storage[STORAGE_KEY], sort_keys=True)
    store = await restart(hass, clock)
    binding, gate = build(store, clock, gateways=[GW])
    assert await exchange(gate, headers=rate(990)) == "admitted"
    store.set_permission(ENTRY, CID, 0, "read_write")
    binding.detach()
    await flush_store(store.store)
    if version != (1, 1):
        assert json.dumps(hass_storage[STORAGE_KEY], sort_keys=True) == kept
        return
    again = await restart(hass, clock)
    assert again.permission(ENTRY, CID, 0) == "read_write"
    assert again.diagnostics()["gateways"] == 1


def test_oa_2b_s07_released_versions_leave_a_gate_row_unused() -> None:
    """OA-2b-S07 (Plan 3.18, table of the way back, row 11): the rows of
    cloud_pauses are read as in the released versions (the reader is
    unchanged since v0.9.5): a row of the gate is kept like any other and
    only runs out; those versions attach no access with this suffix."""
    rows = {
        "pauses": [
            {
                "owner": ENTRY,
                "connection": f"{CID}:{GATE_SERVICE}",
                "remaining": 300,
                "saved_at": 1000.0,
            }
        ]
    }
    assert cloud_pauses._rows(rows, 1100.0) == [
        ((ENTRY, f"{CID}:{GATE_SERVICE}"), 200.0)
    ]
    assert cloud_pauses._rows(rows, 1300.0) == []


@pytest.mark.parametrize("tag", TAGS)
def test_oa_2b_s07_the_code_of_the_tags_reads_a_gate_row(tag: str) -> None:
    """OA-2b-S07 against the code of the released versions (RV-OA-2b K3):
    their own reader of cloud_pauses keeps a row of the gate next to the
    rows of other services and lets it run out like any other."""
    tree = require_tree(tag)
    rows = {
        "pauses": [
            {
                "owner": ENTRY,
                "connection": connection,
                "remaining": 300,
                "saved_at": 1000.0,
            }
            for connection in (CID, f"{CID}:bacon", f"{CID}:{GATE_SERVICE}")
        ]
    }
    script = (
        "import json, sys\n"
        "from custom_components.bosch_buderus_heating.cloud_pauses import _rows\n"
        "rows = json.loads(sys.argv[1])\n"
        "print(json.dumps([sorted([list(key), left] for key, left in"
        " _rows(rows, now)) for now in (1100.0, 1300.0)]))\n"
    )
    done = subprocess.run(
        [sys.executable, "-c", script, json.dumps(rows)],
        cwd=tree,
        env={**os.environ, "PYTHONPATH": str(tree)},
        capture_output=True,
        check=False,
        timeout=120,
    )
    assert done.returncode == 0, done.stderr.decode(errors="replace")[-2000:]
    running, ended = json.loads(done.stdout.decode().strip().splitlines()[-1])
    expected = sorted(
        [list(key), left] for key, left in cloud_pauses._rows(rows, 1100.0)
    )
    assert running == expected
    assert [ENTRY, f"{CID}:{GATE_SERVICE}"] in [key for key, _ in running]
    assert len(running) == 3
    assert ended == []


async def test_oa_2b_s08_a_stop_saves_what_is_delayed(
    hass, hass_storage, clock
) -> None:
    """OA-2b-S08 (Plan 3.7 persistence, RV-OA-2b K5): the book and the
    discovery progress, which wait up to 60 s, are written when Home
    Assistant stops (its final write)."""
    store = await restart(hass, clock)
    _, gate = build(store, clock)
    assert await exchange(gate, headers=rate(999)) == "admitted"
    store.set_permission(ENTRY, CID, 0, "read_write")
    await later(hass, 1)
    first = stored(hass_storage)["gateways"]["1"]["book"]
    store.set_discovery_progress(ENTRY, CID, 0, GW, ["/system"])
    clock.advance(900)
    assert await exchange(gate, headers=rate(999)) == "admitted"
    await later(hass, 1)
    assert stored(hass_storage)["accesses"][f"{ENTRY}:{CID}"]["progress"] == {}
    assert stored(hass_storage)["gateways"]["1"]["book"] == first
    hass.bus.async_fire(EVENT_HOMEASSISTANT_FINAL_WRITE)
    await hass.async_block_till_done()
    data = stored(hass_storage)
    assert data["accesses"][f"{ENTRY}:{CID}"]["progress"] == {
        gateway_digest(GW): ["/system"]
    }
    assert data["gateways"]["1"]["book"] != first


async def test_oa_2b_s09_a_broken_record_never_stops_the_store(
    hass, hass_storage, clock, caplog
) -> None:
    """OA-2b-S09 (B-025, RV-OA-2b W1): a gateway under a number of other
    digits than ASCII ("²", "٣") is left out; a record whose reading fails
    is left out, the rest loads and stays writable; when the reading fails
    as a whole, the store starts empty and never writes."""
    store = await restart(hass, clock)
    _, gate = build(store, clock)
    assert await exchange(gate, headers=rate(990)) == "admitted"
    store.set_permission(ENTRY, CID, 0, "read_write")
    await flush_store(store.store)
    record = stored(hass_storage)["gateways"]["1"]
    marker = CleanupMarker("0.9.6", clock.time(), "ab" * 8).to_data()
    hass_storage[STORAGE_KEY] = envelope(
        {
            "gateways": {
                "1": record,
                "²": {**record, "gateway": gateway_digest(OTHER)},
                "٣": {**record, "gateway": gateway_digest(THIRD)},
            },
            "gates": {},
            "accesses": stored(hass_storage)["accesses"],
            "plants": {f"{ENTRY}:{TARGET}": marker},
        }
    )
    store = await restart(hass, clock)
    assert store.diagnostics()["gateways"] == 1
    assert store.diagnostics()["writable"] is True
    binding = store.bind_gate(NAME, gateways=[GW, OTHER, THIRD], clock=clock)
    assert set(binding.restored["scopes"]) == {GW}
    assert store.cleanup_marker(ENTRY, TARGET) is not None

    with patch.object(RequestGateStore, "_read_plant", side_effect=ValueError("x")):
        store = await restart(hass, clock)
    assert "1 saved records of the request gate were left out" in caplog.text
    diagnostics = store.diagnostics()
    assert (diagnostics["writable"], diagnostics["unreadable"]) == (True, False)
    assert (diagnostics["gateways"], diagnostics["plants"]) == (1, 0)
    assert store.permission(ENTRY, CID, 0) == "read_write"

    kept = json.dumps(hass_storage[STORAGE_KEY])
    with patch.object(RequestGateStore, "_read", side_effect=ValueError("x")):
        try:
            store = await restart(hass, clock)
        except ValueError:
            pytest.fail("a store whose file cannot be read must still start")
    diagnostics = store.diagnostics()
    assert diagnostics["loaded"] is True
    assert (diagnostics["writable"], diagnostics["unreadable"]) == (False, True)
    assert (diagnostics["gateways"], diagnostics["accesses"]) == (0, 0)
    _, gate = build(store, clock)
    assert gate.view(GW) is None
    store.set_permission(ENTRY, CID2, 0, "read_only")
    await later(hass, 61)
    assert json.dumps(hass_storage[STORAGE_KEY]) == kept


async def test_oa_2b_s10_a_file_without_content_goes(hass, hass_storage, clock) -> None:
    """OA-2b-S10 (D14, RV-OA-2b K1/K2): when the last marker goes or a new
    epoch drops the last permission, the file goes; a getter never saves;
    a file left empty goes at the start."""
    store = await restart(hass, clock)
    store.set_cleanup_marker(
        ENTRY, TARGET, CleanupMarker("0.9.6", clock.time(), "ab" * 8)
    )
    await later(hass, 1)
    assert STORAGE_KEY in hass_storage
    store.set_cleanup_marker(ENTRY, TARGET, None)
    await later(hass, 1)
    assert STORAGE_KEY not in hass_storage
    assert store.diagnostics()["saved"] is False

    store.set_permission(ENTRY, CID, 0, "read_write")
    await later(hass, 1)
    assert store.permission(ENTRY, CID, 1) == "unknown"
    assert store.discovery_progress(ENTRY, CID, 1, GW) == ()
    await later(hass, 61)
    assert STORAGE_KEY in hass_storage
    assert f"{ENTRY}:{CID}" in stored(hass_storage)["accesses"]
    store = await restart(hass, clock)
    store.set_discovery_progress(ENTRY, CID, 1, GW, [])
    await later(hass, 61)
    assert STORAGE_KEY not in hass_storage

    hass_storage[STORAGE_KEY] = envelope(
        {"gateways": {}, "gates": {}, "accesses": {}, "plants": {}}
    )
    store = await restart(hass, clock)
    await store.async_sweep([])
    await hass.async_block_till_done()
    assert STORAGE_KEY not in hass_storage


# ------------------------------------------------------------ OA-U-28
@pytest.fixture
async def session():
    import aiohttp

    async with aiohttp.ClientSession() as client:
        yield client


async def test_oa_u28_the_platform_gate_of_an_access(open_web_api, session) -> None:
    """OA-U-28 (FR-41, RT-3, Plan 3.7 "Plattform-Schranke"): GET /gateways
    per access: callers at the same time share one request; never booked
    for a gateway; the list is kept for 1 h; a dialog gets a fresh one, at
    most one request per 10 s; after a 429 without a header the access is
    paused: a dialog is told until when, without a request, the kept list
    is still given while it is valid."""
    from tests.test_request_gate_simulated import wired

    sim = open_web_api
    clock = sim.clock
    gate = RequestGate(POLICY, clock=clock)
    client = wired(sim, session, gate)
    platform = PlatformGate(gate, CID, client.list_gateways, clock=clock)

    def requests() -> int:
        return sum(entry.path == GATEWAYS for entry in sim.journal)

    async def got(*, fresh: bool = False) -> Any:
        """The list, or the reason the gate held the request back."""
        try:
            return await platform.get(fresh=fresh)
        except HeldBack as held:
            return held.reason

    lists = await asyncio.gather(*(got() for _ in range(3)))
    assert requests() == 1
    assert lists[0] and lists[0] is lists[1] is lists[2]
    assert gate.diagnostics()["scopes"] == []
    assert gate.view(sim.gateway.gateway_id) is None
    clock.advance(5)
    assert await got(fresh=True) is lists[0]
    assert requests() == 1
    clock.advance(6)
    fresh = await got(fresh=True)
    assert fresh is not lists[0]
    assert requests() == 2
    clock.advance(1800)
    assert await got() is fresh
    assert requests() == 2
    clock.advance(1801)
    third = await got()
    assert third is not fresh and third != "spacing"
    assert requests() == 3
    clock.advance(11)
    sim.platform_status_next.append(429)
    with pytest.raises(Exception) as error:
        await platform.get(fresh=True)
    assert not isinstance(error.value, HeldBack)
    assert requests() == 4
    clock.advance(11)
    with pytest.raises(HeldBack) as held:
        await platform.get(fresh=True)
    assert held.value.reason == "paused_access"
    assert held.value.until is not None
    assert requests() == 4
    kept = await got()
    assert kept and kept != "paused_access" and requests() == 4
    platform.forget()
    assert await got() == "paused_access"
    assert requests() == 4
    assert gate.unclassified == 0


async def test_oa_ux2_s24_the_saved_book_of_other_programs_is_read_tolerantly(
    hass, hass_storage, clock
) -> None:
    """OA-UX2-S24 (OA-UX2 Teil B, INV-26, B-025): a gateway record of an
    earlier version (without the book of other programs) loads with an empty
    one; a record with a field this version does not know and broken rows in
    that book (not positive, of a wrong type or shape, older than a day)
    keeps its own book, only the readable rows reach the gate (a row ahead
    in time counts now, TOR-KL KL-T1), the gate works on, and the store
    version stays 1.1."""
    store = await restart(hass, clock)
    _, gate = build(store, clock)
    assert await exchange(gate, headers=rate(990)) == "admitted"
    await flush_store(store.store)
    record = stored(hass_storage)["gateways"]["1"]
    assert "foreign" not in record

    def load(gateway: dict[str, Any]) -> None:
        hass_storage[STORAGE_KEY] = envelope(
            {"gateways": {"1": gateway}, "gates": {}, "accesses": {}, "plants": {}}
        )

    load(record)
    store = await restart(hass, clock)
    _, gate = build(store, clock)
    earlier = gate.view(GW)
    assert earlier is not None and earlier.foreign == 0 and earlier.book
    wall = clock.time()
    good = [wall - 1800, 40]
    broken = [
        [wall - 900, -5],
        [wall - 900, 0],
        [wall - 900, "7"],
        [wall - 900, True],
        ["x", 3],
        [wall - 900, 3, 1],
        [wall - 900, 1e15],
        {"slot": wall},
    ]
    ahead, old = [wall + 3600, 7], [wall - 2 * 86400, 9]
    load({**record, "foreign": [good, *broken, ahead, old], "next": {"kept": 1}})
    store = await restart(hass, clock)
    assert store.diagnostics()["gateways"] == 1
    binding, gate = build(store, clock)
    restored = binding.restored["scopes"][GW]
    assert restored.get("foreign") == [
        [float(row[0]), float(row[1])] for row in (good, ahead, old)
    ]
    view = gate.view(GW)
    assert view is not None
    assert view.foreign == 47
    assert view.book == pytest.approx(earlier.book)
    assert await exchange(gate, headers=rate(990)) == "admitted"
    direct = RequestGate(
        POLICY,
        clock=clock,
        restored={
            "version": SNAPSHOT_VERSION,
            "scopes": {GW: {**restored, "foreign": [good, *broken, ahead, old]}},
        },
    )
    assert direct.view(GW).foreign == 47
    await flush_store(store.store)
    saved = hass_storage[STORAGE_KEY]
    assert (saved["version"], saved["minor_version"]) == (1, 1)
    assert [row[1] for row in saved["data"]["gateways"]["1"]["foreign"]] == [40.0, 7.0]
    # TOR-KL KL-B2: a field this version does not know is read over and not
    # written again (the record is rebuilt from the live gate).
    assert "next" not in saved["data"]["gateways"]["1"]


async def test_oa_ux2_s28_the_store_keeps_at_most_97_rows_of_other_programs(
    hass, hass_storage, clock
) -> None:
    """OA-UX2-S28 (TOR-KL KL-B3): a saved book of other programs with more
    rows than the book has slots keeps only the newest MAX_FOREIGN_ROWS
    (96 + 1) rows; the rest of the record stays."""
    store = await restart(hass, clock)
    _, gate = build(store, clock)
    assert await exchange(gate, headers=rate(990)) == "admitted"
    await flush_store(store.store)
    record = stored(hass_storage)["gateways"]["1"]
    wall = clock.time()
    rows = [[wall - 60 * (120 - number), 1] for number in range(120)]
    hass_storage[STORAGE_KEY] = envelope(
        {
            "gateways": {"1": {**record, "foreign": rows}},
            "gates": {},
            "accesses": {},
            "plants": {},
        }
    )
    store = await restart(hass, clock)
    binding, _ = build(store, clock)
    restored = binding.restored["scopes"][GW]
    assert MAX_FOREIGN_ROWS == 97
    assert restored.get("foreign") == [
        [float(start), 1.0] for start, _ in rows[-MAX_FOREIGN_ROWS:]
    ]
    assert restored["book"] == [list(row) for row in record["book"]]
