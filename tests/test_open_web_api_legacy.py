"""Legacy loader, upgrade fixtures and old code in its own process (OA-T0).

Plan 8.1: one copy of the loaders of v0.9.5/v0.9.6-beta.1 with a hash test
(tests/helpers/legacy_loader), upgrade fixtures made by the tag code itself
(tests/fixtures/upgrade) and the frame for the downgrade into the old code
in a separate process via git archive (tests/helpers/old_code_process.py;
OA-M-05/06, killer M-27). Without the tags and without a cache the process
tests skip; BBH_REQUIRE_OLD_CODE=1 makes that a failure (before every beta).
"""

from __future__ import annotations

import ast
import hashlib
import io
import json
import os
import subprocess
import sys
import tarfile
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from homeassistant.const import EVENT_HOMEASSISTANT_FINAL_WRITE
from homeassistant.core import Event, HomeAssistant, callback
from homeassistant.helpers import entity_registry as er

from tests.helpers import legacy_loader, old_code_process
from tests.helpers.legacy_loader import build
from tests.helpers.old_code_process import (
    FIXTURES,
    MARKER,
    REPO,
    TAGS,
    load_fixture,
    require_tree,
)
from tests.helpers.old_code_process import _stable as stable_case
from tests.helpers.old_code_process import replay as old_replay
from tests.helpers.upgrade_cases import (
    CASES,
    DOMAIN,
    INVENTORY_WARNING,
    REGISTRY_FILES,
    flush,
    load_registries,
    prepare_storage,
    replay,
)
from tests.test_local_flow import supported  # noqa: F401  (local replays)

LEGACY = Path(legacy_loader.__file__).parent
COPY = LEGACY / "bosch_buderus_heating"
MANIFEST = json.loads((LEGACY / "MANIFEST.json").read_text(encoding="utf-8"))
UPGRADE = json.loads((FIXTURES / "MANIFEST.json").read_text(encoding="utf-8"))
KINDS = sorted(CASES)
FROZEN = "2026-12-25T01:00:00+00:00"
NOW = datetime(2026, 12, 25, 1, 0, tzinfo=UTC)


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _store(case: dict[str, Any], kind: str) -> tuple[str, Any] | None:
    found = [
        (key, value)
        for key, value in case["storage"].items()
        if key.startswith(f"{DOMAIN}.{kind}")
    ]
    return found[0] if found else None


def _has_tags() -> bool:
    if not (build.ROOT / ".git").exists():
        return False
    done = subprocess.run(
        [
            "git",
            "-C",
            str(build.ROOT),
            "rev-parse",
            "--verify",
            "--quiet",
            "refs/tags/v0.9.5",
        ],
        capture_output=True,
        check=False,
    )
    return done.returncode == 0


def _unique_ids(case: dict[str, Any], entry_id: str) -> dict[str, str]:
    registry = case["storage"].get("core.entity_registry")
    if registry is None:
        return {}
    return {
        row["entity_id"]: row["unique_id"]
        for row in registry["data"]["entities"]
        if row.get("config_entry_id") == entry_id
    }


def _entity_ids(case: dict[str, Any]) -> set[str]:
    (stored,) = case["entries"]
    return set(_unique_ids(case, stored["entry_id"]))


def _known(tag: str, kind: str, case: dict[str, Any]) -> set[str]:
    """Entity IDs the tag itself created for this kind: from the fixture's
    registry, or from the fixture of the same golden plant (AL: A)."""
    found = _entity_ids(case)
    if found:
        return found
    plants = [
        part for part in CASES[kind]["replay"].split("+") if part.startswith("plant:")
    ]
    for other, row in CASES.items():
        if plants and row["replay"] == plants[0]:
            return _entity_ids(load_fixture(tag, other))
    return set()


def _records(stored: dict[str, Any]) -> set[tuple[str, str]]:
    return {(row["platform"], row["unique_id"]) for row in stored["data"]["entities"]}


# --------------------------------------------------------------- the copy
def test_the_legacy_copy_matches_its_manifest() -> None:
    """OA-T0-S20: every copied file, the loader parts and the platform lists
    have the checksums recorded from the tags; a hand edit is noticed."""
    source = MANIFEST["source_tag"]
    for path, by_tag in MANIFEST["files"].items():
        copied = COPY / path
        if path in build.WHOLE:
            assert _sha(copied.read_text(encoding="utf-8")) == by_tag[source], path
    loaders = (COPY / "store_loaders.py").read_text(encoding="utf-8")
    assert _sha(loaders) == MANIFEST["store_loaders_sha256"]
    platforms = (COPY / "platforms.py").read_text(encoding="utf-8")
    assert _sha(platforms) == MANIFEST["platforms_sha256"]
    for path, names in build.PARTS:
        for name, text in build.segments(loaders, names).items():
            assert _sha(text) == MANIFEST["parts"][f"{path}:{name}"], (path, name)


def test_the_legacy_copy_matches_the_tags() -> None:
    """OA-T0-S21: with the tags at hand, the recorded checksums are those of
    the tag files (git show); skipped in a copy without git."""
    if not _has_tags():
        pytest.skip("no git tags here")
    for path, by_tag in MANIFEST["files"].items():
        for tag in MANIFEST["tags"]:
            assert _sha(build.show(tag, path)) == by_tag[tag], (tag, path)


@pytest.mark.parametrize("tag", TAGS)
@pytest.mark.parametrize("kind", KINDS)
def test_the_old_loaders_read_every_upgrade_fixture(tag: str, kind: str) -> None:
    """OA-T0-S22: the entry, the entity inventory, the discovery inventory and
    the shown counters of each fixture are read by the old loaders (AR-05
    frame); a second load comes from the cache."""
    case = load_fixture(tag, kind)
    (entry,) = case["entries"]
    state, snapshot = legacy_loader.load_entry(
        tag,
        entry["entry_id"],
        entry["data"],
        entry["options"],
        version=entry["version"],
        minor_version=entry["minor_version"],
    )
    assert state == "ok", snapshot
    if (found := _store(case, "inventory.")) is not None:
        state, rows = legacy_loader.load_inventory(
            tag, found[1], entry["entry_id"], snapshot["targets"]
        )
        assert state == "ok", rows
    if (found := _store(case, "discovery_inventory.")) is not None:
        state, gateways = legacy_loader.load_discovery(tag, found[1], NOW)
        assert state == "ok" and gateways, gateways
    if (found := _store(case, "counter_sources")) is not None:
        assert legacy_loader.load_counters(tag, found[1])[0] == "ok"
    hits = legacy_loader.stats["hits"]
    legacy_loader.load_entry(
        tag,
        entry["entry_id"],
        entry["data"],
        entry["options"],
        version=entry["version"],
        minor_version=entry["minor_version"],
    )
    assert legacy_loader.stats["hits"] == hits + 1


def test_a_date_entity_in_the_inventory_is_refused_by_v0_9_5_only() -> None:
    """OA-T0-S23: v0.9.6-beta.1 added the date platform; v0.9.5 does not
    load an inventory with a date entity (it falls back to the registry)."""
    case = load_fixture("v0.9.6-beta.1", "A")
    (entry,) = case["entries"]
    target = next(iter(entry["data"]["targets"]))
    binding = next(iter(entry["data"]["bindings"]))
    stored = {
        "version": 1,
        "minor_version": 1,
        "key": "inventory",
        "data": {
            "owner_id": entry["entry_id"],
            "entities": [
                {
                    "platform": "date",
                    "unique_id": "gateway-one:date-test",
                    "target_id": target,
                    "binding_id": binding,
                    "adapter": "pointt",
                    "semantic_key": "date-test",
                    "resource_path": "/system/date",
                }
            ],
        },
    }
    assert (
        legacy_loader.load_inventory(
            "v0.9.6-beta.1", stored, entry["entry_id"], [target]
        )[0]
        == "ok"
    )
    assert legacy_loader.load_inventory(
        "v0.9.5", stored, entry["entry_id"], [target]
    ) == (
        "ignored",
        "invalid_inventory",
    )


def test_newer_files_are_not_read_by_the_old_loaders() -> None:
    """OA-T0-S24: a newer store version and a newer entry version."""
    newer = {"version": 2, "minor_version": 1, "key": "x", "data": {"counters": {}}}
    assert legacy_loader.load_counters("v0.9.5", newer) == (
        "ignored",
        "newer_store_version",
    )
    assert legacy_loader.load_entry(
        "v0.9.5", "owner", {}, {}, version=5, minor_version=1
    ) == (
        "refused",
        "newer_entry_version",
    )
    with pytest.raises(ValueError):
        legacy_loader.load_counters("v0.9.4", newer)


# ------------------------------------------------------- upgrade fixtures
def test_the_upgrade_fixtures_match_their_manifest() -> None:
    """OA-T0-S25: both tags, all five kept kinds (L, AL, A, iCom, RRC), made
    by the tag's own tests, unchanged since."""
    assert sorted(UPGRADE["tags"]) == sorted(TAGS)
    for tag in TAGS:
        cases = UPGRADE["tags"][tag]["cases"]
        assert sorted(cases) == KINDS
        for kind, row in cases.items():
            text = (FIXTURES / tag / f"{kind}.json").read_text(encoding="utf-8")
            assert _sha(text) == row["sha256"], (tag, kind)
            assert row["test"] == CASES[kind]["test"]
            case = json.loads(text)
            assert case["kind"] == kind and len(case["entries"]) == 1
            assert case["entries"][0]["version"] == 4


# ------------------------------------------ old code in its own process
@pytest.mark.old_code_process
@pytest.mark.parametrize(
    ("tag", "kind"), [(tag, kind) for tag in TAGS for kind in KINDS]
)
async def test_the_old_code_loads_what_the_current_code_wrote(
    hass, enable_custom_integrations, hass_storage, request, caplog, freezer, tag, kind
) -> None:
    """OA-M-05 (v0.9.6-beta.1) and OA-M-06 (v0.9.5), frame for the kept kinds
    (G-R): the current code runs a tag fixture for one cycle; the old code
    then loads the result in its own process: the entry loads, the entity
    inventory gives no warning, the old code warns nothing new, the entity
    IDs stay and the entry data and the inventory stay unchanged."""
    require_tree(tag)
    case = load_fixture(tag, kind)
    freezer.move_to(FROZEN)
    prepare_storage(hass_storage, case)
    current = await replay(hass, hass_storage, case, request, caplog)
    assert current["state"] == "loaded", current["warnings"]
    old = (await hass.async_add_executor_job(old_replay, tag, {kind: current["dump"]}))[
        kind
    ]
    assert old["state"] == "loaded", old["warnings"]
    assert not [w for w in old["warnings"] if INVENTORY_WARNING in w]
    assert set(old["warnings"]) <= set(current["warnings"]), old["warnings"]
    assert old["entity_ids_before"] == current["entity_ids"]
    # The old code keeps every entity it knows itself (those of the fixture
    # it made) under the same entity ID and adds none; it may drop an entity
    # of a later version (v0.9.5: the Wi-Fi IPv4 sensor of v0.9.6).
    (written,) = current["dump"]["entries"]
    known = _known(tag, kind, case) or set(current["entity_ids"])
    kept, now = set(old["entity_ids"]), set(current["entity_ids"])
    assert now & known <= kept, sorted(now & known - kept)
    assert kept <= now, sorted(kept - now)
    (reread,) = old["dump"]["entries"]
    for name in ("version", "minor_version", "data", "options"):
        assert reread[name] == written[name], name
    inventory = _store(current["dump"], "inventory.")
    if inventory is not None:
        before = _records(inventory[1])
        after = _records(_store(old["dump"], "inventory.")[1])
        dropped = {
            (entity_id.split(".", 1)[0], unique_id)
            for entity_id, unique_id in _unique_ids(
                current["dump"], written["entry_id"]
            ).items()
            if entity_id in now - kept
        }
        assert after <= before and before - after <= dropped, sorted(before - after)[:5]


# ------------------------------------------------------- parallel test workers
_RACER = """
import os, sys, time
from pathlib import Path
from tests.helpers import old_code_process
archive, ready, count, index = sys.argv[1:]
Path(ready, index).touch()
while len(os.listdir(ready)) < int(count):
    time.sleep(0.001)
print(old_code_process.extract("v0.9.5", "c0ffee", Path(archive).read_bytes()))
"""


def _tar(files: int) -> bytes:
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w") as archive:
        for index in range(files):
            data = f"file {index}\n".encode()
            info = tarfile.TarInfo(f"tree/dir{index % 20}/f{index}.txt")
            info.size = len(data)
            archive.addfile(info, io.BytesIO(data))
    return buffer.getvalue()


def test_parallel_workers_unpack_the_same_tag_safely(tmp_path: Path) -> None:
    """OA-T0-S28: several processes that unpack the same tag at the same time
    (xdist workers, cold cache) all get the one finished tree; none fails,
    nothing half-made stays behind."""
    files = 1500
    archive = tmp_path / "tag.tar"
    archive.write_bytes(_tar(files))
    ready = tmp_path / "ready"
    ready.mkdir()
    cache = tmp_path / "cache"
    env = {**os.environ, "BBH_OLD_CODE_DIR": str(cache), "PYTHONPATH": str(REPO)}
    count = 6
    racers = [
        subprocess.Popen(
            [
                sys.executable,
                "-c",
                _RACER,
                str(archive),
                str(ready),
                str(count),
                str(i),
            ],
            cwd=REPO,
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
        )
        for i in range(count)
    ]
    outputs = [racer.communicate(timeout=120)[0].decode() for racer in racers]
    assert [racer.returncode for racer in racers] == [0] * count, outputs
    tree = cache / "v0.9.5"
    assert {output.strip() for output in outputs} == {str(tree)}
    assert json.loads((tree / MARKER).read_text(encoding="utf-8"))["commit"] == "c0ffee"
    assert len(list((tree / "tree").rglob("*.txt"))) == files
    assert sorted(path.name for path in cache.iterdir()) == ["v0.9.5"]


def test_the_result_cache_key_ignores_only_volatile_places() -> None:
    """OA-T0-S28: registry IDs and times, setup attempt times and the sign-in
    history stay out of the cache key; the same field names in other stores
    (an "id" in the discovery inventory) stay in it."""
    case = {
        "storage": {
            "core.entity_registry": {
                "key": "core.entity_registry",
                "data": {"entities": [{"id": "a", "entity_id": "sensor.x"}]},
            },
            f"{DOMAIN}.local_setup_history.e": {"data": {"attempts": [{"at": 1}]}},
            f"{DOMAIN}.auth_history.e": {"data": {"events": [1]}},
            f"{DOMAIN}.discovery_inventory.e": {"data": {"program": {"id": "p1"}}},
        }
    }
    stored = stable_case(case)["storage"]
    assert stored["core.entity_registry"] == {
        "data": {"entities": [{"entity_id": "sensor.x"}]}
    }
    assert stored[f"{DOMAIN}.local_setup_history.e"] == {"data": {"attempts": [{}]}}
    assert f"{DOMAIN}.auth_history.e" not in stored
    assert stored[f"{DOMAIN}.discovery_inventory.e"]["data"]["program"] == {"id": "p1"}


# --------------------------------------- helper versions in a shared tag tree
_HELPER = '''"""Case module of helper version {name} (OA-T0-S33)."""


def prepare_storage(hass_storage, case):
    hass_storage.update(case.get("storage", {{}}))


async def replay(hass, hass_storage, case, request, caplog):
    return {result}
'''
_FULL = (
    '{"state": "A", "warnings": [], "entity_ids_before": [], "entity_ids": [],'
    ' "states": {}, "dump": case}'
)
# An older helper version: its replay has no "states" yet.
_OLDER = (
    '{"state": "B", "warnings": [], "entity_ids_before": [], "entity_ids": [],'
    ' "dump": case}'
)
# What a tag tree gives the replay test: its own fixtures where the real tree
# has Home Assistant's, and the local fixture of tests/test_local_flow.py.
_TREE_FILES = {
    "pyproject.toml": '[tool.pytest.ini_options]\nasyncio_mode = "auto"\n'
    'asyncio_default_fixture_loop_scope = "function"\n',
    "tests/conftest.py": "import pytest\n\n\n"
    "@pytest.fixture\ndef hass():\n    return object()\n\n\n"
    "@pytest.fixture\ndef hass_storage():\n    return {}\n\n\n"
    "@pytest.fixture\ndef enable_custom_integrations():\n    return None\n\n\n"
    "@pytest.fixture\ndef expected_lingering_timers():\n    return False\n\n\n"
    "@pytest.fixture(autouse=True)\n"
    "def lingering(expected_lingering_timers):\n    return None\n",
    "tests/test_local_flow.py": "import pytest\n\n\n"
    "@pytest.fixture\ndef supported():\n    return None\n",
}


def _shared_tree(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    cache = tmp_path / "cache"
    tree = cache / "v0.9.5"
    for name, text in _TREE_FILES.items():
        (tree / name).parent.mkdir(parents=True, exist_ok=True)
        (tree / name).write_text(text, encoding="utf-8")
    (tree / MARKER).write_text(json.dumps({"tag": "v0.9.5", "commit": "c0ffee"}))
    monkeypatch.setenv("BBH_OLD_CODE_DIR", str(cache))
    return tree


def _helper(tmp_path: Path, name: str, result: str) -> Path:
    path = tmp_path / f"helper_{name}.py"
    path.write_text(_HELPER.format(name=name, result=result), encoding="utf-8")
    return path


@pytest.mark.old_code_process
def test_a_replay_keeps_its_helper_version_when_another_one_installs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """OA-T0-S33 (FIX-TH): two helper versions use the same tag tree (as two
    worktrees share ~/.cache/bosch-old-code). While the process of version A
    starts, version B installs itself in the same tree; A's process still
    imports A's module and A's result is kept under A's key. A stored file
    under A's key that is not a result of A (here B's, as the first cache
    layout could hold one) is not taken. Version B alone (no "states") fails
    the check of the result and stores nothing."""
    tree = _shared_tree(tmp_path, monkeypatch)
    helper_a = _helper(tmp_path, "A", _FULL)
    helper_b = _helper(tmp_path, "B", _OLDER)
    version_a = old_code_process.helper_version(helper_a.read_bytes())
    version_b = old_code_process.helper_version(helper_b.read_bytes())
    assert version_a != version_b
    case: dict[str, Any] = {"entries": [], "storage": {}}
    cache = tmp_path / "cache" / "results"
    cache.mkdir(parents=True)
    key_a = old_code_process._key(tree, version_a, case)
    (cache / f"{key_a}.json").write_text(
        json.dumps({"state": "B", "warnings": [], "dump": case}), encoding="utf-8"
    )
    monkeypatch.setattr(old_code_process, "CASES_SOURCE", helper_a)
    real_run = subprocess.run

    def racing_run(command: list[str], *args: Any, **kwargs: Any) -> Any:
        # The other worktree installs version B between A's install and the
        # start of A's process.
        with monkeypatch.context() as other:
            other.setattr(old_code_process, "CASES_SOURCE", helper_b)
            old_code_process._install(tree)
        return real_run(command, *args, **kwargs)

    monkeypatch.setattr(old_code_process.subprocess, "run", racing_run)
    result = old_code_process.replay("v0.9.5", {"X": case})["X"]
    assert result["state"] == "A" and result["states"] == {}
    stored = json.loads((cache / f"{key_a}.json").read_text("utf-8"))
    assert stored["helper"] == version_a and stored["result"] == result
    modules = sorted(path.name for path in (tree / "tests").glob("owa_upgrade*.py"))
    assert modules == sorted(
        f"owa_upgrade_cases_{version}.py" for version in (version_a, version_b)
    )
    assert (tree / "tests" / f"owa_upgrade_cases_{version_a}.py").read_bytes() == (
        helper_a.read_bytes()
    )
    monkeypatch.setattr(old_code_process.subprocess, "run", real_run)
    monkeypatch.setattr(old_code_process, "CASES_SOURCE", helper_b)
    with pytest.raises(AssertionError, match=f"not one of helper version {version_b}"):
        old_code_process.replay("v0.9.5", {"X": case})
    assert not (cache / f"{old_code_process._key(tree, version_b, case)}.json").exists()


def test_a_stored_result_counts_only_for_its_helper_version(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """OA-T0-S34 (FIX-TH): a stored result counts only with the helper
    version it names and every field of a replay result; a result of the
    first cache layout (no helper version) never counts. The fields are
    those that upgrade_cases.replay returns, and the cache key holds the
    layout and the helper version."""
    tree = _shared_tree(tmp_path, monkeypatch)
    case: dict[str, Any] = {"entries": [], "storage": {}}
    key = old_code_process._key(tree, "a", case)
    assert old_code_process._key(tree, "b", case) != key
    monkeypatch.setattr(old_code_process, "CACHE_LAYOUT", "owa-old-code/1")
    assert old_code_process._key(tree, "a", case) != key
    full: dict[str, Any] = {field: [] for field in old_code_process.RESULT_FIELDS}
    assert old_code_process.checked_result({"helper": "a", "result": full}, "a") == full
    assert old_code_process.checked_result({"helper": "b", "result": full}, "a") is None
    assert old_code_process.checked_result(full, "a") is None
    partial = {key: value for key, value in full.items() if key != "states"}
    checked = old_code_process.checked_result
    assert checked({"helper": "a", "result": partial}, "a") is None
    assert old_code_process.checked_result(None, "a") is None
    source = Path(old_code_process.CASES_SOURCE).read_text(encoding="utf-8")
    replay_function = next(
        node
        for node in ast.walk(ast.parse(source))
        if isinstance(node, ast.AsyncFunctionDef) and node.name == "replay"
    )
    returned = next(
        node.value
        for node in ast.walk(replay_function)
        if isinstance(node, ast.Assign)
        and isinstance(node.value, ast.Dict)
        and [getattr(target, "id", None) for target in node.targets] == ["result"]
    )
    assert isinstance(returned, ast.Dict)
    keys = {key.value for key in returned.keys if isinstance(key, ast.Constant)}
    assert keys == old_code_process.RESULT_FIELDS
    assert "@CASES_MODULE@" in old_code_process.REPLAY_TEST
    assert "@HELPER@" in old_code_process.REPLAY_TEST


async def test_flush_writes_what_is_saved_while_it_writes(
    hass: HomeAssistant, hass_storage: dict[str, Any]
) -> None:
    """OA-T0-S35 (FIX-TH): an entity registered while the stores write (here
    from a listener of the same event) is written as well: flush fires the
    event until no store waits for it."""
    from tests.ha_test_helpers import MockConfigEntry

    entry = MockConfigEntry(domain=DOMAIN, entry_id="flush-entry")
    entry.add_to_hass(hass)
    registry = er.async_get(hass)
    registry.async_get_or_create("sensor", DOMAIN, "first", config_entry=entry)

    @callback
    def late(_event: Event) -> None:
        registry.async_get_or_create("sensor", DOMAIN, "late", config_entry=entry)

    hass.bus.async_listen_once(EVENT_HOMEASSISTANT_FINAL_WRITE, late)
    await flush(hass)
    rows = hass_storage["core.entity_registry"]["data"]["entities"]
    assert {row["unique_id"] for row in rows} >= {"first", "late"}
    assert not hass.bus.async_listeners().get(EVENT_HOMEASSISTANT_FINAL_WRITE)


class _Connections:
    """Sources of an entry as the replay sees them: the Open Web API fails
    once after some loop turns; the second binding never runs."""

    def __init__(self, turns: int) -> None:
        self.turns = turns
        self.snapshot = SimpleNamespace(
            bindings={
                "owa": SimpleNamespace(connection_id="c-owa", adapter="open_web_api"),
                "off": SimpleNamespace(connection_id="c-off", adapter="k40_local"),
            }
        )

    def source_data(self, key: str) -> object | None:
        return None

    def source_failures(self, key: str) -> dict[str, object]:
        self.turns -= key == "owa"
        return {"failures": int(key == "owa" and self.turns < 0)}

    def connection_failures(self, connection_id: str) -> dict[str, object]:
        return {"failures": 0}

    def source_phase(self, key: str) -> str:
        return "unsupported" if key == "off" else "connecting"

    def source_starts(self, key: str) -> dict[str, object]:
        return {}


async def test_the_replay_waits_until_every_source_started_or_failed(
    hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch
) -> None:
    """OA-T0-S36 (FIX-TH): the replay of an OL case writes its state only
    after the first attempt of every source: a failure that comes some loop
    turns later is waited for, a binding that never runs ("unsupported")
    is not; a source that neither starts nor fails ends the wait with its
    state named. FIX-TH (Laststabilität): the limit counts the CPU time of
    the loop's thread (SOURCES_WAIT, at least as many real seconds), so a
    loaded machine does not end the wait early; at the latest SOURCES_CAP
    real seconds end it however little the process ran."""
    from tests.helpers import upgrade_cases

    connections = _Connections(turns=50)
    entry = SimpleNamespace(runtime_data=SimpleNamespace(connections=connections))
    await upgrade_cases.await_sources_started(hass, entry)
    assert connections.turns < 0
    # A loaded machine: every turn takes half a real second, the loop's
    # thread gets one of 20.
    clock = {"wall": 0.0}

    def wall() -> float:
        clock["wall"] += 0.5
        return clock["wall"]

    with monkeypatch.context() as load:
        load.setitem(upgrade_cases._REAL, "monotonic", wall)
        load.setitem(upgrade_cases._REAL, "thread_time", lambda: clock["wall"] / 20)
        slow = _Connections(turns=60)
        entry = SimpleNamespace(runtime_data=SimpleNamespace(connections=slow))
        await upgrade_cases.await_sources_started(hass, entry)
        assert slow.turns < 0 and clock["wall"] > upgrade_cases.SOURCES_WAIT
        clock["wall"] = 0.0
        stuck = _Connections(turns=10**9)
        entry = SimpleNamespace(runtime_data=SimpleNamespace(connections=stuck))
        with pytest.raises(AssertionError, match="neither started nor failed"):
            await upgrade_cases.await_sources_started(hass, entry)
        assert clock["wall"] <= upgrade_cases.SOURCES_CAP + 1.0
    monkeypatch.setattr(upgrade_cases, "SOURCES_WAIT", 0.05)
    stuck = _Connections(turns=10**9)
    entry = SimpleNamespace(runtime_data=SimpleNamespace(connections=stuck))
    named = r"neither started nor failed.*open_web_api"
    with pytest.raises(AssertionError, match=named):
        await upgrade_cases.await_sources_started(hass, entry)


# ------------------------------------- registries on every supported version
def _device_key(row: dict[str, Any]) -> tuple[tuple[str, ...], ...]:
    return tuple(sorted(tuple(item) for item in row.get("identifiers", [])))


def _registry_view(case: dict[str, Any]) -> dict[str, Any]:
    """What a registry file says, without the fields of one version (row
    IDs, times, format): per entity and per device the values that count."""
    storage = case["storage"]
    devices = storage["core.device_registry"]["data"]["devices"]
    by_id = {row["id"]: _device_key(row) for row in devices}
    return {
        "entities": {
            (row["platform"], row["unique_id"]): (
                row["entity_id"],
                by_id.get(row.get("device_id")),
                row.get("disabled_by"),
                row.get("hidden_by"),
                row.get("name"),
                row.get("options") or {},
            )
            for row in storage["core.entity_registry"]["data"]["entities"]
        },
        "devices": {
            _device_key(row): (
                by_id.get(row.get("via_device_id")),
                row.get("name"),
                row.get("model"),
                row.get("area_id"),
            )
            for row in devices
        },
    }


@pytest.mark.parametrize("tag", TAGS)
@pytest.mark.parametrize("kind", ["A", "RRC", "iCom"])
async def test_the_registry_files_of_a_case_load_on_this_version(
    hass, hass_storage, tag, kind
) -> None:
    """OA-T0-S29: the registry files of a fixture are written by Home
    Assistant 2026.12 (device registry version 3); built through the registry
    API they come out in the format of the running version with the same
    entity IDs, devices, via devices, areas, disabled and hidden flags,
    names and options. prepare_storage() leaves the registry files out."""
    from tests.ha_test_helpers import MockConfigEntry

    case = load_fixture(tag, kind)
    prepare_storage(hass_storage, case)
    assert not set(REGISTRY_FILES) & set(hass_storage)
    (stored,) = case["entries"]
    MockConfigEntry(
        domain=DOMAIN, entry_id=stored["entry_id"], unique_id=stored["unique_id"]
    ).add_to_hass(hass)
    await load_registries(hass, case)
    await flush(hass)
    written = {"storage": {key: hass_storage[key] for key in REGISTRY_FILES}}
    assert _registry_view(written) == _registry_view(case)
    # A second load (the way back from the old code) changes nothing.
    await load_registries(hass, case)
    await flush(hass)
    again = {"storage": {key: hass_storage[key] for key in REGISTRY_FILES}}
    assert _registry_view(again) == _registry_view(case)
