"""Old code in a separate process (plan 8.1; OA-M-01/02/05/06, killer M-27).

git archive extracts the whole tree of a tag (code and its own tests) once
into a cache directory; a separate pytest process then runs there:

- capture: one of the tag's own tests creates a case (entry and stored
  files, tests/helpers/upgrade_cases.py) for the upgrade fixtures;
- replay: the old code loads a case that the current code wrote (downgrade)
  and reports whether the entry loads, its warnings, its entity IDs and the
  files after one cycle.

Results are cached per hash of the tag commit, the Python and Home Assistant
versions, the case and the helper version (the hash of the case module and
the replay test), so only a changed case starts the process again. The tag
trees and the results are shared by every worktree on the machine: each
helper version goes into a tag tree under names with its hash and the
process imports exactly those, so a run of another worktree with another
helper version never swaps the module under a running one; every result
names the helper version that made it and is checked against it and the
expected fields before it is kept and when it is read back. Without the tag
(a shallow checkout) and without a cache the tests skip;
BBH_REQUIRE_OLD_CODE=1 turns that into a failure (required before every
beta; the CI job "quality-old-code" sets it). BBH_OLD_CODE_DIR moves the
cache (default ~/.cache/bosch-old-code). Parallel test workers share the
cache: trees are unpacked into a directory of each worker and renamed into
place, results are written atomically.
"""

from __future__ import annotations

import hashlib
import io
import json
import os
import shutil
import subprocess
import sys
import tarfile
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final

import pytest

REPO: Final = Path(__file__).resolve().parents[2]
TAGS: Final = ("v0.9.5", "v0.9.6-beta.1")
CASES_SOURCE: Final = Path(__file__).with_name("upgrade_cases.py")
MARKER: Final = ".owa-tree.json"
PROCESS_TIMEOUT: Final = 900
# The replay test of a tag tree; @CASES_MODULE@ and @HELPER@ are filled in by
# _install (the module of the same helper version and its hash).
REPLAY_TEST: Final = '''"""Written by tests/helpers/old_code_process.py."""
import json
import os
from pathlib import Path

import pytest

from tests.@CASES_MODULE@ import prepare_storage, replay
from tests.test_local_flow import supported  # noqa: F401  (local replays)

HELPER = "@HELPER@"
CASES_DIR = Path(os.environ["BBH_CASES_DIR"])
NAMES = sorted(path.stem for path in CASES_DIR.glob("*.json"))


@pytest.fixture
def case(request):
    return json.loads((CASES_DIR / (request.param + ".json")).read_text("utf-8"))


@pytest.fixture
def stored_files(hass_storage, case):
    prepare_storage(hass_storage, case)


# A debounced refresh the old code leaves after its unload is not a downgrade
# failure; Home Assistant's check only warns about it here.
@pytest.mark.parametrize("expected_lingering_timers", [True])
@pytest.mark.parametrize("case", NAMES, indirect=True)
async def test_replay(
    stored_files, hass, enable_custom_integrations, hass_storage, case, request, caplog
):
    result = await replay(hass, hass_storage, case, request, caplog)
    name = request.node.callspec.params["case"]
    Path(os.environ["BBH_RESULTS_DIR"], name + ".json").write_text(
        json.dumps({"helper": HELPER, "result": result}, sort_keys=True),
        encoding="utf-8",
    )
'''
# The layout of the result cache. In the first layout every tag tree held one
# shared case module and the key held the sources of this worktree: a run of
# another worktree could replace the module between the install and the
# process, and the result of the other helper version was kept under the key
# of this one (FIX-TH: KeyError 'states'). Those results stay in the cache for
# older worktrees; keys of this layout never meet them.
CACHE_LAYOUT: Final = "owa-old-code/2"
# The fields of a replay result (tests/helpers/upgrade_cases.py replay).
RESULT_FIELDS: Final = frozenset(
    {"state", "warnings", "entity_ids_before", "entity_ids", "states", "dump"}
)


def base_dir() -> Path:
    configured = os.environ.get("BBH_OLD_CODE_DIR")
    return Path(configured) if configured else Path.home() / ".cache" / "bosch-old-code"


def _git(*args: str) -> str | None:
    if not (REPO / ".git").exists() or shutil.which("git") is None:
        return None
    done = subprocess.run(
        ["git", "-C", str(REPO), *args],
        capture_output=True,
        check=False,
        timeout=120,
    )
    return done.stdout.decode() if done.returncode == 0 else None


def tag_tree(tag: str) -> Path | None:
    """The extracted tree of the tag, from the cache or made now; None when
    neither the cache nor the tag is there."""
    if tag not in TAGS:
        raise ValueError(f"unknown tag {tag!r}")
    tree = base_dir() / tag
    if (tree / MARKER).is_file():
        return tree
    commit = _git("rev-parse", "--verify", "--quiet", f"refs/tags/{tag}^{{commit}}")
    if not commit:
        return None
    done = subprocess.run(
        ["git", "-C", str(REPO), "archive", "--format=tar", f"refs/tags/{tag}"],
        capture_output=True,
        check=True,
        timeout=300,
    )
    return extract(tag, commit.strip(), done.stdout)


def extract(tag: str, commit: str, archive: bytes) -> Path:
    """Unpack the tag into the cache. Parallel test workers may do this at the
    same time: each one unpacks into a directory of its own and renames it into
    place; the one that comes second finds the finished tree and drops its
    copy."""
    tree = base_dir() / tag
    tree.parent.mkdir(parents=True, exist_ok=True)
    own = Path(tempfile.mkdtemp(prefix=f"{tag}.partial-", dir=tree.parent))
    try:
        with tarfile.open(fileobj=io.BytesIO(archive), mode="r:") as tar:
            tar.extractall(own, filter="data")
        (own / MARKER).write_text(
            json.dumps({"tag": tag, "commit": commit}), encoding="utf-8"
        )
        try:
            own.rename(tree)
        except OSError:
            if not (tree / MARKER).is_file():
                raise
        else:
            return tree
    except BaseException:
        shutil.rmtree(own, ignore_errors=True)
        raise
    shutil.rmtree(own, ignore_errors=True)
    return tree


def _write_atomic(path: Path, text: str) -> None:
    """Readers in other workers see the old file or the whole new one."""
    partial = path.with_name(f".{path.name}.{os.getpid()}.partial")
    partial.write_text(text, encoding="utf-8")
    os.replace(partial, path)


def require_tree(tag: str) -> Path:
    tree = tag_tree(tag)
    if tree is None:
        reason = f"old code {tag} not available (no tag, no {base_dir()})"
        if os.environ.get("BBH_REQUIRE_OLD_CODE") == "1":
            pytest.fail(reason)
        pytest.skip(reason)
    return tree


def commit_of(tree: Path) -> str:
    return json.loads((tree / MARKER).read_text(encoding="utf-8"))["commit"]


@dataclass(frozen=True)
class Installed:
    """One helper version in a tag tree: its hash, the module to import and
    the replay test to run."""

    helper: str
    module: str
    replay_test: str


def helper_version(cases_source: bytes) -> str:
    """The hash of the case module and the replay test."""
    digest = hashlib.sha256()
    for part in (cases_source, REPLAY_TEST.encode()):
        digest.update(hashlib.sha256(part).digest())
    return digest.hexdigest()[:16]


def _install(tree: Path) -> Installed:
    """The case module and the replay test of this helper version, under names
    with its hash (written atomically, never replaced by another version:
    worktrees and parallel test workers share the tree). The source is read
    once, so the hash is that of the installed module."""
    source = CASES_SOURCE.read_bytes()
    helper = helper_version(source)
    module = f"owa_upgrade_cases_{helper}"
    test = f"test_zz_owa_replay_{helper}.py"
    replay_test = REPLAY_TEST.replace("@CASES_MODULE@", module).replace(
        "@HELPER@", helper
    )
    for name, content in ((module + ".py", source), (test, replay_test.encode())):
        target = tree / "tests" / name
        if target.is_file() and target.read_bytes() == content:
            continue
        partial = target.with_name(f".{name}.{os.getpid()}")
        partial.write_bytes(content)
        os.replace(partial, target)
    return Installed(helper, f"tests.{module}", f"tests/{test}")


def checked_result(data: Any, helper: str) -> dict[str, Any] | None:
    """The replay result in a stored file when it comes from this helper
    version and has every field; None otherwise."""
    if not isinstance(data, dict) or data.get("helper") != helper:
        return None
    result = data.get("result")
    if not isinstance(result, dict) or not set(result) >= RESULT_FIELDS:
        return None
    return result


def _pytest(
    tree: Path, args: list[str], env: dict[str, str]
) -> subprocess.CompletedProcess:
    command = [
        sys.executable,
        "-m",
        "pytest",
        "-q",
        "-p",
        "no:cacheprovider",
        "--no-cov",
        "-o",
        "addopts=-p no:respx --strict-markers",
        *args,
    ]
    full_env = {**os.environ, "PYTHONPATH": str(tree), **env}
    full_env.pop("BBH_TEST_TIMES", None)
    return subprocess.run(
        command,
        cwd=tree,
        env=full_env,
        capture_output=True,
        check=False,
        timeout=PROCESS_TIMEOUT,
    )


def _failure(what: str, done: subprocess.CompletedProcess) -> AssertionError:
    text = done.stdout.decode(errors="replace")
    log = base_dir() / "last-failure.log"
    _write_atomic(log, text)
    return AssertionError(
        f"{what} failed (exit {done.returncode}, log {log}):\n{text[-3000:]}"
    )


def capture(tag: str, names: list[str]) -> dict[str, dict[str, Any]]:
    """The cases as the tag's own tests create them (upgrade fixtures)."""
    from tests.helpers.upgrade_cases import CASES

    tree = require_tree(tag)
    installed = _install(tree)
    with tempfile.TemporaryDirectory() as out:
        done = _pytest(
            tree,
            ["-p", installed.module, *(CASES[name]["test"] for name in names)],
            {"BBH_CAPTURE_OUT": out},
        )
        if done.returncode != 0:
            raise _failure(f"capture with {tag}", done)
        found = {
            path.stem: json.loads(path.read_text("utf-8"))
            for path in Path(out).glob("*.json")
        }
    missing = set(names) - set(found)
    if missing:
        raise AssertionError(f"capture with {tag}: no case for {sorted(missing)}")
    return found


FIXTURES: Final = REPO / "tests" / "fixtures" / "upgrade"


def write_fixtures(tag: str, names: list[str]) -> dict[str, str]:
    """Create the upgrade fixtures of one tag with its own code and tests and
    record them in tests/fixtures/upgrade/MANIFEST.json."""
    cases = capture(tag, names)
    manifest_path = FIXTURES / "MANIFEST.json"
    manifest = (
        json.loads(manifest_path.read_text("utf-8")) if manifest_path.is_file() else {}
    )
    manifest.setdefault(
        "generator", "python -m tests.helpers.old_code_process TAG KIND..."
    )
    manifest.setdefault(
        "note",
        "Synthetic: created by the tag's own tests (tests/helpers/upgrade_cases.py"
        " CASES); entry and stored files after that test.",
    )
    tags = manifest.setdefault("tags", {})
    entry = tags.setdefault(tag, {"commit": commit_of(require_tree(tag)), "cases": {}})
    entry["commit"] = commit_of(require_tree(tag))
    written: dict[str, str] = {}
    for name, case in sorted(cases.items()):
        text = json.dumps(case, sort_keys=True, separators=(",", ":")) + "\n"
        path = FIXTURES / tag / (name + ".json")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8", newline="\n")
        written[name] = hashlib.sha256(text.encode()).hexdigest()
        entry["cases"][name] = {"test": _case_test(name), "sha256": written[name]}
    manifest_path.write_text(
        json.dumps(manifest, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    return written


def _case_test(name: str) -> str:
    from tests.helpers.upgrade_cases import CASES

    return CASES[name]["test"]


def load_fixture(tag: str, name: str) -> dict[str, Any]:
    return json.loads((FIXTURES / tag / (name + ".json")).read_text("utf-8"))


# Values that differ from run to run without changing what the old code
# loads stay out of the cache key, each only where it is volatile: the whole
# sign-in history, the random IDs and times of the registry rows, the times
# of the setup attempts and the name of the store wrapper. The same field
# names elsewhere (an "id" in the discovery inventory) stay in the key.
_VOLATILE_FILES: Final = (".auth_history.",)
_REGISTRIES: Final = ("core.entity_registry", "core.device_registry")
_REGISTRY_LISTS: Final = ("entities", "devices", "deleted_entities", "deleted_devices")
_REGISTRY_FIELDS: Final = frozenset({"id", "device_id", "created_at", "modified_at"})
_HISTORIES: Final = ("_history.",)
_ATTEMPT_FIELDS: Final = frozenset({"at", "age_s"})


def _drop(rows: Any, fields: frozenset[str]) -> Any:
    if not isinstance(rows, list):
        return rows
    return [
        {key: item for key, item in row.items() if key not in fields}
        if isinstance(row, dict)
        else row
        for row in rows
    ]


def _stable_store(name: str, value: Any) -> Any:
    if not isinstance(value, dict):
        return value
    store = {key: item for key, item in value.items() if key != "key"}
    data = store.get("data")
    if not isinstance(data, dict):
        return store
    if name in _REGISTRIES:
        data = {
            key: _drop(item, _REGISTRY_FIELDS) if key in _REGISTRY_LISTS else item
            for key, item in data.items()
        }
    elif any(part in name for part in _HISTORIES) and "attempts" in data:
        data = {**data, "attempts": _drop(data["attempts"], _ATTEMPT_FIELDS)}
    return {**store, "data": data}


def _stable(case: dict[str, Any]) -> dict[str, Any]:
    storage = {
        key: _stable_store(key, value)
        for key, value in case.get("storage", {}).items()
        if not any(part in key for part in _VOLATILE_FILES)
    }
    return {**case, "storage": storage}


def _runtime() -> bytes:
    """The Python and Home Assistant versions: a result of one test
    environment does not count for another."""
    from homeassistant.const import __version__ as ha_version

    return f"{sys.version}|{ha_version}".encode()


def _key(tree: Path, helper: str, case: dict[str, Any]) -> str:
    digest = hashlib.sha256()
    for part in (
        CACHE_LAYOUT.encode(),
        commit_of(tree).encode(),
        _runtime(),
        helper.encode(),
        json.dumps(_stable(case), sort_keys=True).encode(),
    ):
        digest.update(hashlib.sha256(part).digest())
    return digest.hexdigest()


def replay(tag: str, cases: dict[str, dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """The old code loads each case once; cached per hash. A stored result of
    another helper version or without every field counts as missing."""
    tree = require_tree(tag)
    installed = _install(tree)
    cache = base_dir() / "results"
    cache.mkdir(parents=True, exist_ok=True)
    keys = {name: _key(tree, installed.helper, case) for name, case in cases.items()}
    results: dict[str, dict[str, Any]] = {}
    for name, key in keys.items():
        hit = cache / (key + ".json")
        if hit.is_file():
            found = checked_result(json.loads(hit.read_text("utf-8")), installed.helper)
            if found is not None:
                results[name] = found
    todo = {name: case for name, case in cases.items() if name not in results}
    if todo:
        with tempfile.TemporaryDirectory() as work:
            cases_dir, results_dir = Path(work, "cases"), Path(work, "results")
            cases_dir.mkdir()
            results_dir.mkdir()
            for name, case in todo.items():
                (cases_dir / (name + ".json")).write_text(json.dumps(case), "utf-8")
            done = _pytest(
                tree,
                [installed.replay_test],
                {"BBH_CASES_DIR": str(cases_dir), "BBH_RESULTS_DIR": str(results_dir)},
            )
            if done.returncode != 0:
                raise _failure(f"replay with {tag}", done)
            for name in todo:
                text = (results_dir / (name + ".json")).read_text("utf-8")
                found = checked_result(json.loads(text), installed.helper)
                if found is None:
                    raise AssertionError(
                        f"replay with {tag}: the result of {name} is not one of"
                        f" helper version {installed.helper} with the fields"
                        f" {sorted(RESULT_FIELDS)}: {text[:300]}"
                    )
                _write_atomic(cache / (keys[name] + ".json"), text)
                results[name] = found
    return results


if __name__ == "__main__":
    from tests.helpers.upgrade_cases import CASES

    _tag, *_names = sys.argv[1:]
    for _name, _digest in write_fixtures(_tag, _names or sorted(CASES)).items():
        print(_tag, _name, _digest[:12])
